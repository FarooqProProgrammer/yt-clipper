import shutil
import subprocess

import pytest

import storyboard


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")
def test_video_probe_and_frame_extraction(tmp_path):
    source = tmp_path / "sample.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24",
        "-t", "2", "-c:v", "mpeg4", "-y", str(source),
    ], check=True)
    duration, has_audio = storyboard.probe_video(source)
    assert 1.9 <= duration <= 2.1
    assert has_audio is False
    frames = storyboard.extract_frames(source, tmp_path, duration)
    assert len(frames) == 8
    assert all(frame.stat().st_size > 0 for frame in frames)
