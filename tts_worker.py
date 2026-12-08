"""Persistent JSON-lines speech worker, launched using the existing TTS Python."""
import contextlib
import errno
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time

from core import speech_runtime
from player import speech_text

PROTOCOL_OUT = sys.stdout
PCM_PEAK_LIMIT = 10 ** (-1 / 20)  # Leave 1 dB of headroom in the saved WAV.


def with_pcm_headroom(audio):
    peak = float(audio.abs().amax())
    if peak > PCM_PEAK_LIMIT:
        return audio * (PCM_PEAK_LIMIT / peak)
    return audio


def emit(kind, **fields):
    PROTOCOL_OUT.write(json.dumps({'type': kind, **fields}, ensure_ascii=False) + '\n')
    PROTOCOL_OUT.flush()


@contextlib.contextmanager
def sampling_progress(model, request_id, total):
    forward = getattr(model, 'forward_with_encoded_conditions', None)
    if not callable(forward):
        yield
        return

    step = 0

    def forward_with_progress(*args, **kwargs):
        nonlocal step
        result = forward(*args, **kwargs)
        # The independent RF sampler makes one batched denoiser call per step.
        step += 1
        if step <= total:
            emit('progress', request_id=request_id, step=step, total=total)
        return result

    had_override = 'forward_with_encoded_conditions' in vars(model)
    model.forward_with_encoded_conditions = forward_with_progress
    try:
        yield
    finally:
        if had_override:
            model.forward_with_encoded_conditions = forward
        else:
            del model.forward_with_encoded_conditions


@contextlib.contextmanager
def recording_slot(directory):
    directory.mkdir(parents=True, exist_ok=True)
    # A worker orphaned by an application crash may still finish its recording.
    with (directory / 'worker.lock').open('a+b') as lock:
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EDEADLK):
                    raise
                time.sleep(0.25)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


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
            output = Path(job['output'])
            work = output.parent / '.work'
            slot = recording_slot(work) if request_id else contextlib.nullcontext()
            with slot:
                if request_id and output.is_file():
                    emit('done', request_id=request_id, output=job['output'])
                    continue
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
                    steps = 40
                    request = SamplingRequest(text=spoken, ref_wav=job['reference'],
                        lora_adapter=job['adapter'], num_steps=steps, seed=42, cfg_guidance_mode='independent')
                    with sampling_progress(runtime.model, request_id, steps):
                        result = runtime.synthesize(request, log_fn=lambda _: None)
                    audio = with_pcm_headroom(result.audio)
                    if request_id:
                        staging = work / output.name
                        try:
                            save_wav(staging, audio, result.sample_rate)
                            os.replace(staging, output)
                        finally:
                            staging.unlink(missing_ok=True)
                    else:
                        save_wav(output, audio, result.sample_rate)
                emit('done', request_id=request_id, output=job['output'], total=time.perf_counter()-started,
                     inference=time.perf_counter()-inference_start,
                     adapter=job['adapter'], sample_rate=result.sample_rate,
                     active_adapters=list(runtime.model.active_adapters))
        except Exception as exc:
            emit('error', request_id=request_id, message=str(exc))


if __name__ == '__main__':
    main()
