from app.system import parse_controls, parse_volume


def test_parse_volume_reads_last_percentage():
    output = """
Simple mixer control 'Digital',0
  Capabilities: pvolume pswitch
  Playback channels: Front Left - Front Right
  Limits: Playback 0 - 100
  Mono:
  Front Left: Playback 73 [73%] [0.00dB] [on]
  Front Right: Playback 73 [73%] [0.00dB] [on]
"""
    assert parse_volume(output) == 73


def test_parse_volume_handles_missing_control():
    assert parse_volume("") is None
    assert parse_volume("no percentage here") is None


def test_parse_controls():
    output = """Simple mixer control 'Digital',0
Simple mixer control 'PCM',0
"""
    assert parse_controls(output) == ["Digital", "PCM"]
