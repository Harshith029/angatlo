"""The words on a label come from a photo, and her answers from a chat, so anyone can send a long run of spaces, digits
or dots. A rule must never take long over one: the bot answers one message at a time, so it would stand still.

Each rule file runs in a separate Python, so a slow pattern fails its test instead of hanging the whole run."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import angatlo

SOURCE_ROOT = Path(angatlo.__file__).resolve().parents[1]  # src, for a separate Python
LONGEST_SECONDS = 1.0  # for one text; a pattern that looks at each character once needs a few thousandths
GIVE_UP_SECONDS = 60
TIME_THE_RULES = '''
import time
LENGTH = 20_000  # ten times the longest field a label reader may return
WORDS = {words}
RUNS = (" ", "1", ".", "-", ",", "/", "(", "a", "1 ", "1.", "1,", "soy & ")
def rules(text):
    {calls}
slowest = 0.0
for word in WORDS:
    for run in RUNS:
        text = word + run * (LENGTH // len(run)) + "x"
        start = time.perf_counter()
        rules(text)
        slowest = max(slowest, time.perf_counter() - start)
        if slowest > {limit}:
            raise SystemExit(f"{{slowest:.1f}} s on {{word!r}} and then {{run!r}} again and again")
print("fast enough")
'''
CALLS = {  # the words that start this rule's patterns, then what to time
    "allergens": (("", "ins", "soy", "peanut"),
                  "from angatlo.rules.allergens import declared_groups, detect_allergen_groups\n"
                  "    detect_allergen_groups((text,)); declared_groups('contains ' + text)"),
    "nutrition": (("", "energy", "per", "protein 1"),
                  "from angatlo.rules.nutrition_values import PER_100, has_values, nutrition_problems\n"
                  "    PER_100.search(text); has_values(text); nutrition_problems(text)"),
    "dates": (("", "5 dec", "dec", "1"),
              "from angatlo.rules.printed_dates import printed_date\n"
              "    printed_date(text)"),
    "quantity": (("", "1", "2 packs of"),
                 "from angatlo.rules.quantity import UnclearQuantity, parse_quantity\n"
                 "    for words in (text, text + ' 5 g', '5 g ' + text, text[:-1] + ' g', text[:-1] + '/2 kg'):\n"
                 "        try: parse_quantity(words)\n"
                 "        except UnclearQuantity: pass"),
}


@pytest.mark.parametrize("rule", CALLS)
def test_a_long_run_of_the_same_characters_never_makes_a_rule_slow(rule):
    """"energy" and 800 spaces took 5.5 seconds in the nutrition check, and twice the spaces took eight times as long."""
    words, calls = CALLS[rule]
    script = TIME_THE_RULES.format(words=words, calls=calls, limit=LONGEST_SECONDS)
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=GIVE_UP_SECONDS,
                          check=False, env={**os.environ, "PYTHONPATH": str(SOURCE_ROOT)})
    assert done.stdout.strip() == "fast enough", done.stderr[-500:]
