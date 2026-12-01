"""Real media assertions for audio metadata and time-domain alignment."""
import json
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from dragontools.tests.ci_requirements import external_media_environment
from dragontools.tests.test_review11_audio import _audio, _mapping, _rules
from dragontools.core.audio_sync_planner import AudioSyncPlanner
from dragontools.core.media_analyzer import analyze_media
from dragontools.rules.audio_plan import compute_audio_track_plan
from dragontools.worker.audio_mux_plan_service import AudioMuxPlanService
from dragontools.worker.audio_mux_output_verifier import AudioMuxOutputVerifier
from dragontools.worker.audio_mux_job import AudioMuxJobRunner

pytestmark = pytest.mark.media_integration


def run(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr[-3000:]
    return result


@pytest.fixture
def tools():
    env = external_media_environment()
    if not env.ffmpeg or not env.ffprobe:
        pytest.skip('FFmpeg/ffprobe unavailable')
    return NS(ffmpeg=env.ffmpeg, ffprobe=env.ffprobe)


@pytest.mark.parametrize("container", ["mkv", "mp4"])
def test_real_audio_mux_copies_existing_eac3_instead_of_encoding_dts(tmp_path, tools, container):
    source = tmp_path / "dual-audio.mkv"
    output = tmp_path / f"selected.{container}"
    run([
        tools.ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
        "testsrc2=size=128x72:rate=25:duration=1", "-f", "lavfi", "-i",
        "anullsrc=r=48000:cl=5.1(side)", "-t", "1",
        "-map", "0:v", "-map", "1:a", "-map", "1:a",
        "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a:0", "dca", "-strict", "experimental", "-b:a:0", "1509k",
        "-c:a:1", "eac3", "-b:a:1", "640k",
        "-metadata:s:a:0", "language=deu", "-metadata:s:a:1", "language=deu",
        str(source),
    ])
    media = analyze_media(str(source), tools)
    selected, = plan = compute_audio_track_plan(media.audio_streams, None, container, rules=_rules())
    assert selected.stream.index == media.audio_streams[1].index
    assert not selected.needs_transcode

    planner = AudioMuxPlanService(tools=tools)
    run(planner.build_ffmpeg_cmd(str(source), str(output), plan))

    def packet_hashes(path, stream):
        payload = json.loads(run([
            tools.ffprobe, "-v", "error", "-select_streams", stream, "-show_packets",
            "-show_data_hash", "sha256", "-show_entries", "packet=data_hash", "-of", "json", str(path),
        ]).stdout)
        return [packet["data_hash"] for packet in payload["packets"]]

    hashes = packet_hashes(output, "a:0")
    assert hashes and hashes == packet_hashes(source, "a:1")


@pytest.mark.parametrize('channels,layout,codec,title', [
    (1,'mono','aac','Deutsch AAC Mono 128kbps'),
    (2,'stereo','aac','Deutsch AAC Stereo 256kbps'),
    (6,'5.1','eac3','Deutsch EAC3 5.1 640kbps'),
])
def test_real_audio_mux_preserves_flags_language_and_target_format(tmp_path, tools, channels, layout, codec, title):
    source=tmp_path/'Quelle ä.mkv'; output=tmp_path/'Ausgabe ü.mkv'
    run([tools.ffmpeg,'-y','-v','error','-f','lavfi','-i','testsrc2=size=128x72:rate=24000/1001:duration=1',
         '-f','lavfi','-i',f'anullsrc=r=48000:cl={layout}', '-t','1','-c:v','libx264',
         '-preset','ultrafast','-c:a','pcm_s16le','-metadata:s:a:0','language=ger',
         '-disposition:a:0','default+forced',str(source)])
    media=analyze_media(str(source), tools)
    plan=compute_audio_track_plan(media.audio_streams,None,'mkv',rules=_rules(),apply_language_rules=False)
    planner=AudioMuxPlanService(tools=tools)
    contract=planner.build_expected_contract(str(source),media,plan)
    run(planner.build_ffmpeg_cmd(str(source),str(output),plan))
    payload=json.loads(run([tools.ffprobe,'-v','error','-show_streams','-of','json',str(output)]).stdout)
    audio=next(s for s in payload['streams'] if s['codec_type']=='audio')
    assert audio['codec_name']==codec and audio['channels']==channels
    assert audio['tags']['language']=='deu' and audio['tags']['title']==title
    assert audio['disposition']['forced']==1 and audio['disposition']['default']==1
    verified=AudioMuxOutputVerifier(ffprobe_path=tools.ffprobe).verify(output_path=str(output),expected_duration_ms=1000,expected_contract=contract)
    assert verified.ok, verified.messages


@pytest.mark.parametrize('offset', [-.25,.25])
@pytest.mark.parametrize('speed', [1.0,24000/25025])
@pytest.mark.parametrize('segmented', [False,True])
def test_real_fractional_tempo_and_signed_offsets_align_audio_pulse(tmp_path, tools, offset, speed, segmented):
    source=tmp_path/'pulse.wav'; output=tmp_path/'aligned.wav'
    expression=r'if(between(t\,1\,1.2)\,0.8*sin(2*PI*440*t)\,0)'
    run([tools.ffmpeg,'-y','-v','error','-f','lavfi','-i',f'aevalsrc={expression}:s=48000:d=4', '-c:a','pcm_s16le',str(source)])
    mapping=_mapping([_audio(1)])
    mapping.source_info.duration_s=4; mapping.target_info.duration_s=4
    mapping.source_info.fps_label='25'; mapping.target_info.fps_label='24000/1001'
    mapping.target_info.frame_rate_mode='VFR'
    mapping.speed_factor=speed; mapping.offset_s=offset
    cuts=None
    if segmented:
        from dragontools.tests.test_patch11_second_review import _cut
        mapping.mode='C'
        cuts=[_cut(2,2.2,speed*2+offset,speed*2.2+offset)]
    plan=AudioSyncPlanner().build_plan(mapping,cut_results=cuts)
    assert not plan.blocked
    run([tools.ffmpeg,'-y','-v','error','-i',str(source),'-af',plan.filter_graph,'-c:a','pcm_s16le',str(output)])
    with wave.open(str(output),'rb') as handle:
        assert handle.getnframes()==192000
        samples=np.frombuffer(handle.readframes(handle.getnframes()),dtype='<i2').astype(float)
    energy=np.sqrt(np.mean(samples.reshape(-1,480)**2,axis=1))
    start=np.flatnonzero(energy>2000)[0]*.01
    assert start==pytest.approx((1-offset)/speed,abs=.045)


@pytest.mark.parametrize("with_timed_text_and_chapter", [False, True])
def test_real_audio_mux_job_publishes_verified_output_and_keeps_source(
    tmp_path, tools, monkeypatch, with_timed_text_and_chapter,
):
    from dragontools.tests.test_patch11_second_review import Signal
    source=tmp_path/'Quelle Ω.mkv'
    run([tools.ffmpeg,'-y','-v','error','-f','lavfi','-i','testsrc2=size=128x72:rate=25:duration=1',
         '-f','lavfi','-i','sine=frequency=440:duration=1','-c:v','libx264','-preset','ultrafast',
         '-c:a','aac','-metadata:s:a:0','language=deu',str(source)])
    if with_timed_text_and_chapter:
        subtitle = tmp_path / "de.srt"
        subtitle.write_text("1\n00:00:00,250 --> 00:00:00,900\nDragonTools\n", encoding="utf-8")
        chapter = tmp_path / "chapters.txt"
        chapter.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Intro\n",
                           encoding="utf-8")
        mp4 = source.with_suffix(".mp4")
        run([tools.ffmpeg, "-y", "-v", "error", "-i", str(source), "-i", str(subtitle), "-i", str(chapter),
             "-map", "0", "-map", "1:s", "-map_chapters", "2", "-c", "copy", "-c:s", "mov_text",
             "-metadata:s:s:0", "language=deu", "-metadata:s:s:0", "handler_name=Deutsch", str(mp4)])
        source = mp4
    before=source.read_bytes()
    worker=NS(tools=tools,progress_file=Signal(),log_line=Signal(),file_result=Signal(),
        overwrite_original=False,abort_requested=False,abort_type='sofort',run_ffmpeg_with_progress=lambda cmd,*a:run(cmd).returncode)
    planner=AudioMuxPlanService(tools=tools)
    def unexpected_probe(*args, **kwargs):
        pytest.fail("AudioMux started a second source probe")
    if not with_timed_text_and_chapter:
        monkeypatch.setattr(planner, "run_source_probe", unexpected_probe)
    AudioMuxJobRunner(worker,planner=planner,verifier=AudioMuxOutputVerifier(ffprobe_path=tools.ffprobe)).run(str(source))
    assert worker.file_result.values[-1][1] is True
    output = Path(worker.file_result.values[-1][2])
    assert output.is_file()
    if with_timed_text_and_chapter:
        payload = json.loads(run([tools.ffprobe, "-v", "error", "-show_chapters", "-show_streams",
                                  "-of", "json", str(output)]).stdout)
        intro, = payload["chapters"]
        assert intro["tags"]["title"] == "Intro"
        assert float(intro["start_time"]) == pytest.approx(0.0, abs=0.05)
        assert float(intro["end_time"]) == pytest.approx(1.0, abs=0.05)
        subtitle_stream, = [stream for stream in payload["streams"] if stream["codec_type"] == "subtitle"]
        assert subtitle_stream["codec_name"] == "subrip"
        assert subtitle_stream["tags"]["title"] == "Deutsch"
        assert subtitle_stream["tags"]["language"] == "deu"
        assert not any(stream["codec_type"] == "data" for stream in payload["streams"])
        packets = json.loads(run([tools.ffprobe, "-v", "error", "-select_streams", "s:0",
                                  "-show_entries", "packet=pts_time,duration_time", "-of", "json", str(output)]).stdout)
        cue, = packets["packets"]
        assert float(cue["pts_time"]) == pytest.approx(0.25, abs=0.05)
        assert float(cue["duration_time"]) == pytest.approx(0.65, abs=0.01)
    assert source.read_bytes()==before
    assert not list(tmp_path.glob('dragontools_audio_mux_*'))
