"""One isolated, offline media generation process. Input is private JSON on stdin."""
import gc
import json
import os
from pathlib import Path
import sys
import threading
import time
from contextlib import closing

os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
os.environ['PYTORCH_ENABLE_MPS_FALLBACK'] = '1'


def progress(message):
    print(json.dumps({'message': message}, ensure_ascii=False), flush=True)


def watch_parent(pid):
    # macOS reparents a worker to launchd when the local server exits unexpectedly.
    while os.getppid() == pid:
        time.sleep(1)
    os._exit(1)


def export_video(frames, output):
    from imageio_ffmpeg import write_frames
    writer = write_frames(str(output), frames[0].size, fps=16, codec='libx264',
                          output_params=['-movflags', '+faststart'])
    with closing(writer):
        writer.send(None)
        for frame in frames:
            writer.send(frame.convert('RGB').tobytes())


def main():
    job = json.load(sys.stdin)
    if 'parent_pid' in job:
        threading.Thread(target=watch_parent, args=(job['parent_pid'],), daemon=True).start()
    models = Path(job['models'])
    output = Path(job['output'])
    if job['kind'] == 'image':
        from mflux.models.common.config import ModelConfig
        from mflux.models.flux2.variants import Flux2Klein
        progress('正在加载本地图片模型')
        model = Flux2Klein(model_path=str(models / 'image'),
                           model_config=ModelConfig.flux2_klein_4b(), quantize=4)
        progress('正在生成图片，首次运行需要编译')
        image = model.generate_image(seed=job['seed'], prompt=job['prompt'],
                                     num_inference_steps=4, width=512, height=512)
        image.image.save(output, format='PNG')
    else:
        import torch
        from transformers import T5EncoderModel, AutoTokenizer
        from diffusers import LTXPipeline
        if not torch.backends.mps.is_available():
            raise RuntimeError('视频生成需要 Apple 芯片的 Metal 支持')
        progress('正在理解视频描述')
        encoder = T5EncoderModel.from_pretrained(
            models / 'video-text', torch_dtype=torch.bfloat16, local_files_only=True).to('mps')
        tokenizer = AutoTokenizer.from_pretrained(models / 'video-text', local_files_only=True)
        helper = LTXPipeline(scheduler=None, text_encoder=encoder, tokenizer=tokenizer,
                             transformer=None, vae=None)
        with torch.inference_mode():
            positive, positive_mask, negative, negative_mask = helper.encode_prompt(
                prompt=job['prompt'], negative_prompt='blurry, distorted, low quality',
                do_classifier_free_guidance=True, device='mps', max_sequence_length=128)
        del helper, encoder, tokenizer
        gc.collect()
        torch.mps.empty_cache()
        progress('正在加载短视频模型')
        pipe = LTXPipeline.from_pretrained(
            models / 'video', text_encoder=None, tokenizer=None,
            torch_dtype=torch.bfloat16, local_files_only=True).to('mps')
        pipe.vae.enable_tiling()
        def step(pipeline, index, timestep, kwargs):
            progress(f'正在生成短视频 · {index + 1}/30 步')
            return kwargs
        frames = pipe(
            prompt_embeds=positive, prompt_attention_mask=positive_mask,
            negative_prompt_embeds=negative, negative_prompt_attention_mask=negative_mask,
            width=512, height=320, num_frames=33, frame_rate=16,
            num_inference_steps=30, guidance_scale=3,
            generator=torch.Generator(device='cpu').manual_seed(job['seed']),
            callback_on_step_end=step).frames[0]
        progress('正在保存视频')
        export_video(frames, output)
    progress('已完成')


if __name__ == '__main__':
    main()
