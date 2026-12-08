from creative_pipeline.config import Preset
from creative_pipeline.video import probe_video, transcode

from .conftest import make_video, needs_ffmpeg


@needs_ffmpeg
def test_transcode_exact_size(tmp_path):
    src = make_video(tmp_path / "in.mp4", (1280, 720))
    info = probe_video(src)
    assert (info.width, info.height) == (1280, 720) and info.has_audio
    out = tmp_path / "out.mp4"
    r = transcode(src, out, info, Preset("v", "mp4", 480, 480, "cover", max_bytes=5_000_000),
                  enc_preset="ultrafast")
    o = probe_video(out)
    assert (o.width, o.height) == (480, 480)
    assert not r.over_limit and r.quality == "crf23"


@needs_ffmpeg
def test_transcode_flags_over_limit(tmp_path):
    src = make_video(tmp_path / "in.mp4", (640, 360), audio=False)
    info = probe_video(src)
    r = transcode(src, tmp_path / "o.mp4", info, Preset("v", "mp4", max_bytes=100),
                  enc_preset="ultrafast")
    assert r.over_limit and r.quality == "crf30"
