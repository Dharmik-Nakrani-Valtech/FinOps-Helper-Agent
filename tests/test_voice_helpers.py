"""The pure voice helpers in app.js (command words, text prepared for speech), run with node when it is installed."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "web/chat/static/chat/app.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def run_helper(expression: str):
    src = JS.read_text()
    helpers = src[src.index("/* voice-helpers:start") : src.index("/* voice-helpers:end */")]
    code = f"{helpers}\nconsole.log(JSON.stringify({expression}));"
    cmd = ["node", "-e", code]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)  # noqa: S603
    return json.loads(out.stdout)


@pytest.mark.parametrize(
    ("said", "command"),
    [
        ("Stop.", "stop"),
        ("stop listening", "stop"),
        ("Hang up", "stop"),
        ("Goodbye", "stop"),
        ("Never mind!", "cancel"),
        ("Repeat that", "repeat"),
        ("stop the forecast job", None),  # only a whole utterance is a command
        ("what is the top cost driver", None),
    ],
)
def test_only_whole_utterances_are_commands(said, command):
    assert run_helper(f"voiceCommand({json.dumps(said)})") == command


def test_speech_text_drops_markdown_tables_and_the_source_line():
    answer = "## Top\n\n| Service | Cost |\n|---|---|\n| Compute | 1,100.00 USD |\n- **BigQuery**: 800 USD\nSource: x"
    spoken = run_helper(f"plainForSpeech({json.dumps(answer)})")
    assert spoken == "Top Service, Cost Compute, 1,100.00 USD BigQuery: 800 USD"


def test_long_answers_are_cut_and_the_screen_is_mentioned():
    spoken = run_helper('plainForSpeech("word ".repeat(1000))')
    assert len(spoken) < 1600 and spoken.endswith("The rest of the answer is on screen.")
