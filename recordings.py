"""List and manage completed recordings inside the application audio directory."""

from dataclasses import dataclass
from pathlib import Path
import wave


def duration(path):
    with wave.open(str(path), 'rb') as recording:
        frames = recording.getnframes()
        if frames <= 0:
            raise ValueError('录音没有音频数据。')
        recording.setpos(frames - 1)
        if len(recording.readframes(1)) != recording.getnchannels() * recording.getsampwidth():
            raise ValueError('录音文件不完整。')
        return frames / recording.getframerate()


@dataclass(frozen=True)
class Recording:
    path: Path
    seconds: float | None
    size: int
    message: dict | None


class RecordingLibrary:
    def __init__(self, directory, history):
        self.directory = Path(directory).resolve()
        self.history = history

    def recordings(self, pending=None):
        messages = {Path(row['audio']).resolve(): row for row in self.history.recording_messages()}
        if pending:
            pending = Path(pending).resolve()
        items = []
        for path in self.directory.glob('*.wav'):
            if path.resolve() == pending or path.is_symlink():
                continue
            try:
                stat = path.stat()
                if not path.is_file():
                    continue
            except OSError:
                continue
            try:
                seconds = duration(path)
            except (OSError, EOFError, wave.Error, ValueError):
                seconds = None
            items.append((stat.st_mtime, Recording(path, seconds, stat.st_size, messages.get(path))))
        items.sort(key=lambda item: item[0], reverse=True)
        return [recording for _, recording in items]

    def delete(self, path):
        path = Path(path)
        if path.is_symlink() or path.resolve().parent != self.directory or path.suffix.lower() != '.wav':
            raise ValueError('请选择应用录音目录中的 WAV 文件。')
        path = path.resolve()
        matches = [row['id'] for row in self.history.recording_messages()
                   if row['id'] is not None and Path(row['audio']).resolve() == path]
        path.unlink(missing_ok=True)
        self.history.detach_recordings(matches, path)
