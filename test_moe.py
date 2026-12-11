"""Sparse model availability, launch configuration and UI regression."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import app


class SparseModelTests(unittest.TestCase):
    def test_incomplete_weight_is_not_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            weight = Path(tmp) / 'model.gguf'
            with patch.object(app, 'MOE_MODEL', weight), patch.object(app, 'MOE_SIZE', 8):
                self.assertFalse(app.moe_available())
                weight.write_bytes(b'GGUFtest')
                self.assertTrue(app.moe_available())
                weight.write_bytes(b'bad!test')
                self.assertFalse(app.moe_available())

    def test_launch_is_bounded_and_text_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(app, 'DATA', Path(tmp)), patch.object(app, 'LLAMA', '/usr/bin/true'), \
                 patch.object(app, 'PROCESSES', {}), patch.object(app, 'port_in_use', return_value=False), \
                 patch.object(app, 'model_info', return_value=None), patch.object(app, 'moe_available', return_value=True), patch.object(app, 'check_moe_memory'), \
                 patch.object(app.subprocess, 'Popen') as launch:
                app.start_model('moe')
                args = launch.call_args.args[0]
                for flag, value in [('-c', '4096'), ('-ngl', '99'), ('--parallel', '1'),
                                    ('--alias', 'aurora-qwen35-moe'), ('-m', str(app.MOE_MODEL))]:
                    self.assertEqual(args[args.index(flag) + 1], value)
                self.assertNotIn('--mmproj', args)
                self.assertIn('--no-context-shift', args)
                self.assertEqual(args[args.index('--cache-ram') + 1], '0')
                self.assertEqual(args[args.index('-n') + 1], '1024')

    def test_ollama_resident_model_blocks_second_load(self):
        with patch.object(app, 'request_json', return_value={'models': [{'name': 'other'}]}):
            with self.assertRaisesRegex(RuntimeError, 'Ollama'):
                app.check_moe_memory()

    def test_critical_pressure_blocks_new_load(self):
        with patch.object(app, 'request_json', return_value={'models': []}), patch.object(app.resource_monitor, 'command', return_value='4'):
            with self.assertRaisesRegex(RuntimeError, '严重'):
                app.check_moe_memory()

    def test_sparse_prompt_budget(self):
        import generation
        import json
        settings = json.dumps({'default_generation_settings': {'n_ctx': 4096}}).encode()
        messages = [{'role': 'system', 'content': 'system'}, {'role': 'user', 'content': 'old'},
                    {'role': 'assistant', 'content': 'old answer'}, {'role': 'user', 'content': 'current'}]
        def api(url, payload, cancelled, timeout=10):
            if url.endswith('/apply-template'):
                return {'prompt': str(len(payload['messages']))}
            return {'tokens': list(range(4000 if payload['content'] == '4' else 20))}
        with patch.object(generation, '_receive', return_value=iter([settings])), patch.object(generation, 'request_json', side_effect=api):
            result = generation.prepare_payload('http://model/v1/chat/completions',
                       {'model': 'aurora-qwen35-moe', 'messages': messages, 'max_tokens': 9000,
                        'chat_template_kwargs': {'enable_thinking': True}}, lambda: False)
        self.assertEqual(result['max_tokens'], 1024)
        self.assertEqual(result['messages'], [messages[0], messages[-1]])
        self.assertFalse(result['chat_template_kwargs']['enable_thinking'])

    def test_oversized_current_question_is_rejected_without_truncation(self):
        import generation
        import json
        settings = json.dumps({'default_generation_settings': {'n_ctx': 4096}}).encode()
        messages = [{'role': 'system', 'content': 'system'}, {'role': 'user', 'content': 'current'}]
        def api(url, payload, cancelled, timeout=10):
            return {'prompt': 'rendered'} if url.endswith('/apply-template') else {'tokens': list(range(4096))}
        with patch.object(generation, '_receive', return_value=iter([settings])), patch.object(generation, 'request_json', side_effect=api):
            with self.assertRaisesRegex(ValueError, '35B'):
                generation.prepare_payload('http://model/v1/chat/completions',
                    {'model': 'aurora-qwen35-moe', 'messages': messages}, lambda: False)
        self.assertEqual(messages[-1]['content'], 'current')

    def test_persistent_critical_pressure_stops_only_owned_model(self):
        process = Mock()
        process.poll.return_value = None
        with patch.object(app, 'PROCESSES', {'moe': process}), patch.object(app, 'MODEL_ERRORS', {}), \
             patch.object(app.resource_monitor, 'command', side_effect=['4', '1', '4', '4']) as sample, \
             patch.object(app.time, 'sleep'):
            app.watch_moe_memory(process)
            self.assertEqual(sample.call_count, 4)
            process.terminate.assert_called_once()
            self.assertIn('严重内存压力', app.MODEL_ERRORS['moe'])

    def test_stale_watcher_never_stops_replacement_model(self):
        old = Mock()
        old.poll.return_value = None
        with patch.object(app, 'PROCESSES', {'moe': Mock()}):
            app.watch_moe_memory(old)
        old.terminate.assert_not_called()

    def test_model_replaced_during_pressure_sample_has_no_stale_error(self):
        old = Mock()
        old.poll.return_value = None
        models = {'moe': old}
        calls = []
        def sample(args):
            calls.append(args)
            if len(calls) == 2:
                models['moe'] = Mock()
            return '4'
        with patch.object(app, 'PROCESSES', models), patch.object(app, 'MODEL_ERRORS', {}), \
             patch.object(app.resource_monitor, 'command', side_effect=sample), patch.object(app.time, 'sleep'):
            app.watch_moe_memory(old)
            self.assertEqual(app.MODEL_ERRORS, {})
        old.terminate.assert_not_called()

    def test_incomplete_summary_is_not_saved(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DATA', Path(tmp)), \
             patch.object(app, 'model_info', return_value='aurora-qwen35-moe'), \
             patch.object(app.memory_engine, 'pending', return_value=[{'id': 1, 'role': 'user', 'content': 'test'}]), \
             patch.object(app, 'request_json', return_value={'choices': [{'message': {'content': 'partial'}, 'finish_reason': 'length'}]}) as request:
            with self.assertRaisesRegex(RuntimeError, '未生成完整'):
                app.summarize_session(1, 'moe', force=True)
            self.assertEqual(request.call_args.args[1]['max_tokens'], 400)
            with app.database() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM summaries').fetchone()[0], 0)

    def test_ui_offers_sparse_model(self):
        html = (Path(app.__file__).parent / 'index.html').read_text()
        self.assertIn('<option value="moe">', html)
        self.assertIn("['text','qwen27b','moe'].includes", html)


if __name__ == '__main__':
    unittest.main()
