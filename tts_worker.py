"""Persistent JSON-lines speech worker, launched using the existing TTS Python."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from core import speech_runtime
from player import speech_text

PROTOCOL_OUT = sys.stdout


def emit(kind, **fields):
    PROTOCOL_OUT.write(json.dumps({'type': kind, **fields}, ensure_ascii=False) + '\n')
    PROTOCOL_OUT.flush()


def ensure_gpu_available():
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command',
        "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?\\.exe$' "
        "-and $_.CommandLine -match '(train\\.py|prepare_training|encode_dataset)' } | Select-Object -ExpandProperty ProcessId"],
        capture_output=True, text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=20)
    if result.returncode:
        raise RuntimeError('无法确认显卡训练状态，请稍后重试。')
    if result.stdout.strip():
        raise RuntimeError('检测到训练或素材编码任务，请完成后再生成语音。')


def main():
    config = speech_runtime()
    if 'hf_home' in config:
        os.environ['HF_HOME'] = str(config['hf_home'])
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_XET'] = '1'
    repo = config['repo']
    directories = [repo / '.venv/Lib/site-packages/torch/lib']
    if 'ffmpeg' in config:
        directories.insert(0, config['ffmpeg'])
    handles = [os.add_dll_directory(str(p)) for p in directories if p.is_dir()]
    os.environ['PATH'] = os.pathsep.join(map(str, directories)) + os.pathsep + os.environ.get('PATH', '')
    sys.path.insert(0, str(repo))
    runtime = None
    for line in sys.stdin:
        job = json.loads(line)
        request_id = job.get('request_id')
        started = time.perf_counter()
        try:
            if not {'checkpoint', 'codec'} <= config.keys():
                raise ValueError('请在 data/speech-runtime.json 中配置语音底模和 codec。')
            if not job['text'].strip() or len(job['text']) > 350:
                raise ValueError('请输入1至350字的日语台词。')
            spoken = speech_text(job['text'])
            if len(spoken)>350:
                raise ValueError('姓名注音后的日语台词超过350字，请缩短台词。')
            ensure_gpu_available()
            for p in (Path(job['adapter']) / 'adapter_config.json',
                      Path(job['adapter']) / 'adapter_model.safetensors', Path(job['reference'])):
                if not p.is_file():
                    raise FileNotFoundError(str(p))
            with contextlib.redirect_stdout(sys.stderr):
                from irodori_tts.inference_runtime import InferenceRuntime, RuntimeKey, SamplingRequest, save_wav
                if runtime is None:
                    emit('status', request_id=request_id, message='正在加载本地语音底模，首次加载需要一些时间…')
                    runtime = InferenceRuntime.from_key(RuntimeKey(
                        checkpoint=str(config['checkpoint']),
                        codec_repo=str(config['codec']),
                        model_device='cuda', model_precision='bf16', codec_device='cpu'))
                emit('status', request_id=request_id, message='正在生成角色语音…')
                inference_start = time.perf_counter()
                result = runtime.synthesize(SamplingRequest(text=spoken,
                    ref_wav=job['reference'], lora_adapter=job['adapter'], num_steps=40, seed=42),
                    log_fn=lambda _: None)
                save_wav(job['output'], result.audio, result.sample_rate)
            emit('done', request_id=request_id, output=job['output'], total=time.perf_counter()-started,
                 inference=time.perf_counter()-inference_start,
                 adapter=job['adapter'], sample_rate=result.sample_rate,
                 active_adapters=list(runtime.model.active_adapters))
        except Exception as exc:
            emit('error', request_id=request_id, message=str(exc))


if __name__ == '__main__':
    main()
