"""Patterns only scroll and screen-survey phrases use (Haejo Live).

``live_intent`` imports a name from here only once an utterance holds the text that
pattern itself requires ("스크롤"/"scroll"; "번", "number " or "no "; a matched survey
sentence), so an amount, a locate or a saved Flow never compiles them. The idle
warm-up in ``live_runtime`` imports this module right after ``live_intent``, so a
directive spoken after launch never waits on it either. Every pattern compiles at
import and nothing here reads a file or the environment. The patterns are unchanged
from ``live_intent``; their grammar is described there next to ``_scroll`` and
``_survey``.
"""
from __future__ import annotations

import re

# --- scroll (live_intent._scroll) --------------------------------------------------
_SCROLL_RAW = re.compile(r'[가-힣A-Za-z ]+\.?')
_SCROLL_WORD = re.compile(r'스크롤|(?<![a-z])scroll')
_SCROLL_DIRECTION = re.compile(r'위|아래|밑|(?<![a-z])(?:top|bottom|up|down)(?![a-z])')
_EN_NEGATION = re.compile(r'(?<![a-z])(?:don t|dont|do not|never|not|no)(?![a-z])')
# "<direction> ... 스크롤해 줘" or "scroll up/down ..." with a missing or other amount.
_SCROLL_UNIT = re.compile(r'(?:맨|조금더|좀더|더|조금|좀|많이|살짝|약간|한참)?(?:위|아래|밑)(?:로|쪽으로)'
                          r'[가-힣0-9%]{0,8}?스크롤(?:해|해줘|해주세요|해요|하자)?')
_SCROLL_UNIT_EN = re.compile(r'(?:please )?scroll (?:up|down|to the top|to the bottom)(?: [a-z0-9 %]{1,24})?')

# --- screen survey (live_intent._survey) ----------------------------------------------
_SURVEY_RAW = re.compile(r"[가-힣A-Za-z ']+[?.]?")
_NUMBER_ONLY_KO = re.compile(r'[0-9]{1,2}번(?:이|은|는|을|를|의)?(?:위치|자리)?')
_NUMBER_ONLY_EN = re.compile(r'(?:where is|wheres|find|show me|show|highlight) (?:the )?(?:number|no) [0-9]{1,2}'
                             r'(?: please)?')
