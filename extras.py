"""Parts of orca-duet MCP that only compute: they never run orca, never send, and call no AI.

- "spoken": what a read tool adds for a conversation by voice. It is put together from the fields Orca
  returned (title, question, replies): an order, numbers, lengths, and what is missing. Nothing is
  summarized or reworded here; that is the work of the Claude that talks to the owner.
- the small records of the state folder that the added tools keep (what was put aside "for later", which
  replies were returned before, what catch_up saw last time).
- what is taken out of `orca bot work list` and out of the events of an item for "progress".

server.py checks the type of every text of Orca before it comes here (its _summ_item), and it decides
what may be read at all. A form this file does not know is a ValueError; server.py reports it as an error
and never as "nothing there".
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets
from pathlib import Path

# ---------------------------------------------------------------- spoken

TOPIC_MAX = 80          # what it is about: the first sentence of the question
NAME_MAX = 30           # the name of a choice (its label)
EFFECT_MAX = 60         # what choosing it changes: the first sentence of its detail
REASON_MAX = 120        # the reason of the recommendation
CHOICES_AT_ONCE = 4     # how many choices the instructions ask Claude to read in one turn

# Where a sentence ends: a Japanese or Western full stop, a question or exclamation mark, or a line break.
# A "." counts only before white space or at the end, so "1.4.305" and "a.b" stay whole.
_SENTENCE_END_RE = re.compile(r"[。！？!?]|\.(?=\s|$)|[\r\n]")

# The words a bot writes in front of the reason of its recommendation (see "How a bot writes a question
# that can be heard" in the README). Without one of them there is no reason to read out: none is made up.
REASON_MARKS = ("推奨の理由:", "推奨の理由：", "reason for the recommendation:", "recommended because:")

# Words that hint that an answer may let something leave the computer or be lost: sent, published, deleted,
# paid. Looked for in the title, the question and the replies. This is a net with holes (a bot can say it
# in other words), so nothing of the protection depends on it: it only tells Claude to read the operation
# out and to wait for a clear yes. The protection is the mark, the question key, one answer per question,
# and the receiving bot asking once more.
_CAREFUL_EN_RE = re.compile(r"\b(send|sent|publish|delet|remov|push|releas|deploy|pay|upload)\w*", re.I)
CAREFUL_JA = ("公開", "送信", "送る", "送り", "送っ", "削除", "消す", "消し", "消去", "支払", "アップロード")


def _flat(text: str) -> str:
    return " ".join(text.split())


def first_sentence(text, limit: int) -> tuple[str, bool, bool]:
    """(the first sentence of a text as one line, whether it was cut at `limit`, whether the text goes on
    after it). "" for no text."""
    if not isinstance(text, str) or not text.strip():
        return "", False, False
    text = text.strip()
    m = _SENTENCE_END_RE.search(text)
    end = len(text) if m is None else (m.start() if m.group() in "\r\n" else m.end())
    head, rest = _flat(text[:end]), text[end:].strip()
    if not head:                        # (the text began with a line break only; cannot happen after strip)
        return "", False, bool(rest)
    if len(head) > limit:
        return head[:limit], True, True
    return head, False, bool(rest)


def reason_of(text) -> tuple[str, bool]:
    """The reason a bot gave for its recommendation: the sentence after one of REASON_MARKS in the question,
    and whether it was cut. ("", False) when the bot wrote none."""
    if not isinstance(text, str):
        return "", False
    low = text.casefold()
    for mark in REASON_MARKS:
        at = low.find(mark)
        if at >= 0:
            reason, cut, _ = first_sentence(text[at + len(mark):], REASON_MAX)
            if reason:
                return reason, cut
    return "", False


def careful(texts) -> dict:
    """{"flag": whether one of the careful words is in the texts, "words": which ones (at most 5)}."""
    found: list = []
    for t in texts:
        if not isinstance(t, str):
            continue
        for m in _CAREFUL_EN_RE.finditer(t):
            found.append(m.group().casefold())
        found += [w for w in CAREFUL_JA if w in t]
    words = list(dict.fromkeys(found))[:5]
    return {"flag": bool(words), "words": words}


def _spoken_question(d: dict, q_text: str, position: str, key, cut: set, more: set) -> dict:
    ask_src = d.get("question") or d.get("prompt") or q_text
    ask, ask_cut, ask_more = first_sentence(ask_src, TOPIC_MAX)
    if ask_cut:
        cut.add("ask")
    if ask_more:
        more.add("question")
    replies = d.get("replies") or d.get("options") or []
    choices, missing, recommended = [], [], []
    for n, r in enumerate(replies, 1):
        name = _flat(r.get("label") or "")
        name_cut = len(name) > NAME_MAX
        if name_cut:
            name = name[:NAME_MAX]
            cut.add("name")
        effect, e_cut, e_more = first_sentence(r.get("detail"), EFFECT_MAX)
        if e_cut:
            cut.add("effect")
        if e_more:
            more.add("detail")
        if not effect and "effect" not in missing:
            missing.append("effect")
        is_rec = r.get("recommended") is True
        if is_rec:
            recommended.append(n)
        choices.append({"n": n, "name": name, "effect": effect or None, "recommended": is_rec})
        if name_cut:
            choices[-1]["nameCut"] = True       # this very name is shorter than the label
    # Two labels that begin alike (or are alike) have the same spoken name: each says which others share it.
    by_name: dict = {}
    for c in choices:
        by_name.setdefault(c["name"].casefold(), []).append(c["n"])
    for c in choices:
        same = [n for n in by_name[c["name"].casefold()] if n != c["n"]]
        if same:
            c["sameNameAs"] = same
    out = {"position": position, "ask": ask, "choices": choices}
    if any("sameNameAs" in c for c in choices):
        out["sameNames"] = True
    if isinstance(d.get("notShown"), str):
        out["notShown"] = d["notShown"]         # (more replies than this server passes on)
        more.add("replies")
    if d.get("multi") is True:
        out["multi"] = True
    if not choices:
        missing.insert(0, "choices")
        out["recommendation"] = None
    elif not recommended:
        missing.append("recommendation")
        out["recommendation"] = None
    else:
        reason, r_cut = reason_of(d.get("question") or d.get("prompt") or "")
        if not reason:
            reason, r_cut = reason_of(q_text)
        if r_cut:
            cut.add("reason")
        first = recommended[0]
        out["recommendation"] = {"n": first, "name": choices[first - 1]["name"], "by": "bot",
                                 "reason": reason or None}
        if len(recommended) > 1:
            out["recommendation"]["also"] = recommended[1:]
        if not reason:
            missing.append("recommendation_reason")
    out["missing"] = missing
    if key:
        out["questionKey"] = key
    return out


def spoken_item(summ: dict, can_answer: bool) -> dict:
    """The parts of one item for a conversation by voice, from what server._summ_item returned (so every
    text here was already checked to be text, and cut to the lengths of that function).

    Order, which is also the order to say it in: topic, then for each question what is asked, the choices
    (number, name, what choosing it changes), the bot's recommendation and its reason. `missing` names what
    the bot did not write; nothing is filled in. `can_answer`: whether answer_item is on."""
    q = summ.get("question")
    cut: set = set()
    more: set = set()
    title = summ.get("title") or ""
    texts = [title]
    out: dict = {"topic": {"bot": summ.get("bot"), "number": summ.get("number")}}
    if not q:
        about, a_cut, _ = first_sentence(title, TOPIC_MAX)
        if a_cut:
            cut.add("topic")
        out["topic"]["about"] = about
        wait = summ.get("wait") or {}
        waiting_for, w_cut, w_more = first_sentence(wait.get("text"), TOPIC_MAX)
        if w_cut:
            cut.add("waitingFor")
        if w_more:
            more.add("wait")
        out["kind"] = "waiting"
        out["waitingFor"] = waiting_for or None
        out["questions"] = []
        texts.append(wait.get("text"))
    else:
        q_text = q.get("text") or ""
        about, a_cut, a_more = first_sentence(q_text or title, TOPIC_MAX)
        if a_cut:
            cut.add("topic")
        if a_more:
            more.add("question")
        out["topic"]["about"] = about
        out["kind"] = "question"
        decisions = q.get("decisions") or [{}]
        total = len(decisions)
        questions = []
        for n, d in enumerate(decisions, 1):
            key = d.get("questionKey") or (q.get("questionKey") if total == 1 else None)
            questions.append(_spoken_question(d, q_text, f"{n} of {total}", key, cut, more))
            texts += [d.get("question"), d.get("prompt")]
            for r in d.get("replies") or d.get("options") or []:
                texts += [r.get("label"), r.get("detail")]
        out["questions"] = questions
        texts.append(q_text)
        if q.get("notShown"):
            more.add("decisions")
    out["careful"] = careful(texts)
    has_key = any("questionKey" in one for one in out["questions"])
    out["answerWith"] = "answer_item" if (can_answer and has_key and summ.get("status", "").replace("-", "_")
                                          == "needs_you") else "orca_window"
    out["more"] = sorted(more)
    out["cut"] = sorted(cut)
    return out


def compare_replies(decisions, decision: int, a: int, b: int) -> dict:
    """Two replies of one decision, side by side, with their own numbers. ValueError (with a sentence for
    the caller) when the numbers do not name two different replies of that decision."""
    if not decisions:
        raise ValueError("this item's question offers no choices, so there is nothing to compare")
    if not (isinstance(decision, int) and not isinstance(decision, bool) and 1 <= decision <= len(decisions)):
        raise ValueError(f"decision must be between 1 and {len(decisions)} (which question of the item)")
    d = decisions[decision - 1]
    replies = d.get("replies") or d.get("options") or []
    for n in (a, b):
        if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(replies)):
            raise ValueError(f"compare_a and compare_b must be between 1 and {len(replies)} (the numbers of two "
                             f"choices of that question)")
    if a == b:
        raise ValueError("compare_a and compare_b name the same choice")

    def one(n: int) -> dict:
        r = replies[n - 1]
        return {"n": n, "label": r.get("label"), "detail": r.get("detail"),
                "recommended": r.get("recommended") is True}
    out = {"decision": decision, "choices": len(replies), "a": one(a), "b": one(b),
           "note": ("These are the bot's own words for the two choices, with their numbers as the item has "
                    "them. What you say about the difference is your reading: say so, and never put it into "
                    "answer_item as the user's words. Comparing sends nothing and answers nothing.")}
    if "questionKey" in d:
        out["questionKey"] = d["questionKey"]
    return out


# ---------------------------------------------------------------- small records of the state folder

def read_json(path: Path):
    """The object in a JSON file, or None when there is no file or it is not a JSON object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path: Path, obj: dict) -> None:
    """Write a JSON file in one step (a temporary file, then a rename). Raises OSError."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def parse_time(text):
    """A time this server wrote (ISO 8601 with a zone), or None."""
    if not isinstance(text, str):
        return None
    try:
        t = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def item_id(bot: str, number) -> str:
    return f"{bot}#{number}"


# ---- "for later" (snooze): only this server knows; Orca and the bot are not told.

SNOOZE_HOURS_MAX = 168
SNOOZE_KEEP = 200


def snooze_load(path: Path, now: _dt.datetime) -> dict:
    """{"<bot>#<number>": {"until", "at", "event"}} for what is put aside and not yet due. An entry in
    another form, or one whose time is over, is left out. A file that cannot be read puts nothing aside:
    the items are then listed as usual."""
    data = read_json(path) or {}
    out = {}
    for key, rec in (data.get("items") or {}).items() if isinstance(data.get("items"), dict) else ():
        if not (isinstance(key, str) and isinstance(rec, dict) and isinstance(rec.get("event"), str)):
            continue
        until = parse_time(rec.get("until"))
        if until is None or until <= now:
            continue
        out[key] = {"until": rec["until"], "at": rec.get("at") if isinstance(rec.get("at"), str) else "",
                    "event": rec["event"]}
    return out


def snooze_save(path: Path, items: dict) -> None:
    keep = dict(list(items.items())[-SNOOZE_KEEP:])
    write_json(path, {"items": keep})


def is_snoozed(entry, event: str) -> bool:
    """True when the item is put aside and still asks what it asked then. An item that asks something new
    comes back by itself."""
    return isinstance(entry, dict) and entry.get("event") == event


# ---- which replies were returned before ("heard")

HEARD_KEEP = 500


def heard_load(path: Path) -> list:
    data = read_json(path) or {}
    ids = data.get("ids")
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def heard_add(path: Path, ids) -> None:
    new = [i for i in ids if isinstance(i, str) and i]
    if not new:
        return
    before = heard_load(path)
    merged = list(dict.fromkeys(before + new))[-HEARD_KEEP:]
    if merged != before:
        write_json(path, {"ids": merged})


# ---- what catch_up saw last time

BOOKMARK_DAYS = 7


def caught_load(path: Path):
    """What catch_up saw the last time it moved its mark: {"at", "readAt"?, "items": {"<bot>#<n>": {"event",
    "status"}}, "bookmark"?}, or None for the first time and for a file in another form. "readAt" (the time
    to the microsecond) tells two marks apart that hold the same items: catch_up moves the mark only when
    it is still the very mark it compared with."""
    data = read_json(path)
    if not data or parse_time(data.get("at")) is None or not isinstance(data.get("items"), dict):
        return None
    items = {}
    for key, rec in data["items"].items():
        if (isinstance(key, str) and isinstance(rec, dict) and isinstance(rec.get("event"), str)
                and isinstance(rec.get("status"), str)):
            items[key] = {"event": rec["event"], "status": rec["status"]}
    out = {"at": data["at"], "items": items}
    if parse_time(data.get("readAt")) is not None:
        out["readAt"] = data["readAt"]
    mark = data.get("bookmark")
    if (isinstance(mark, dict) and isinstance(mark.get("bot"), str) and isinstance(mark.get("number"), int)
            and not isinstance(mark.get("number"), bool) and isinstance(mark.get("event"), str)
            and parse_time(mark.get("at")) is not None):
        out["bookmark"] = {k: mark[k] for k in ("bot", "number", "event", "at")}
    later = data.get("later")
    if isinstance(later, list) and later:
        # the items the call that wrote this mark did not get to (not read, or read and not listed)
        out["later"] = [k for k in later if isinstance(k, str) and k in items]
    return out


def bookmark_alive(mark, now: _dt.datetime) -> bool:
    at = parse_time((mark or {}).get("at"))
    return at is not None and now - at <= _dt.timedelta(days=BOOKMARK_DAYS)


# ---------------------------------------------------------------- progress: the work a bot started

WORK_ACTIVE_MAX = 10
WORK_DONE_STATES = frozenset({"completed", "done", "failed", "canceled", "cancelled", "stopped"})
_WORD_RE = re.compile(r"[a-z][a-z0-9_-]{0,30}")


def work_summary(result: dict) -> dict:
    """What `orca bot work list --bot <name> --json` says, cut down to: how many workers are in each state,
    and for those that are not finished the title, the kind of agent, the state, whether it is idle, when
    it started and whether it has a pull request. No workspace, no ids, no link. (Seen with Orca 1.4.305:
    result.items[] = {id, title, agent, state, idle?, dispatchId, workspace, server, pr, startedAt, source}.)
    ValueError when the answer has another form."""
    items = result.get("items")
    if not isinstance(items, list):
        raise ValueError("no list of work")
    counts: dict = {}
    active = []
    for w in items:
        if not isinstance(w, dict):
            raise ValueError("a worker is not an object")
        state, agent, title, started = w.get("state"), w.get("agent"), w.get("title"), w.get("startedAt")
        if not isinstance(state, str) or not _WORD_RE.fullmatch(state):
            raise ValueError("a worker's state is not a plain word")
        if agent is not None and not (isinstance(agent, str) and _WORD_RE.fullmatch(agent.lower())):
            raise ValueError("a worker's agent is not a plain word")
        if title is not None and not isinstance(title, str):
            raise ValueError("a worker's title is not text")
        if started is not None and (isinstance(started, bool) or not isinstance(started, (int, float))):
            raise ValueError("a worker's start time is not a number")
        idle = w.get("idle")
        if idle is not None and not isinstance(idle, bool):
            raise ValueError("a worker's idle is not a yes/no")
        counts[state] = counts.get(state, 0) + 1
        if state not in WORK_DONE_STATES:
            one = {"title": (title or "")[:200], "agent": agent, "state": state, "startedAt": started,
                   "hasPullRequest": w.get("pr") is not None}
            if idle is not None:
                one["idle"] = idle
            active.append(one)
    active.sort(key=lambda x: x["startedAt"] or 0, reverse=True)
    out = {"counts": counts, "notFinished": active[:WORK_ACTIVE_MAX]}
    if len(active) > WORK_ACTIVE_MAX:
        out["notShown"] = len(active) - WORK_ACTIVE_MAX
    return out


EVENTS_AFTER_MAX = 20
_EVENT_NUM_RE = re.compile(r"e([0-9]{1,12})")


def events_after(events, event_id: str) -> dict:
    """What happened in an item after the event that asked a question: for each later event its number, its
    kind, who did it (bot, owner, ...), a change of status (from, to) and the time. Never a text.
    "After" is by the numbers Orca gave the events of this one item, not by times that are close.
    ValueError when the events have another form."""
    m = _EVENT_NUM_RE.fullmatch(event_id or "")
    if m is None or not isinstance(events, list):
        raise ValueError("no usable event number")
    asked = int(m.group(1))
    later = []
    seen_question = False
    for e in events:
        if not isinstance(e, dict) or not isinstance(e.get("data"), dict) or not isinstance(e.get("actor"), dict):
            raise ValueError("an event lacks data or actor")
        em = _EVENT_NUM_RE.fullmatch(e.get("id") if isinstance(e.get("id"), str) else "")
        if em is None:
            raise ValueError("an event has no usable number")
        n = int(em.group(1))
        if n == asked:
            seen_question = True
        if n <= asked:
            continue
        one = {"id": e["id"]}
        for name, value in (("kind", e.get("kind")), ("by", e["actor"].get("kind")),
                            ("from", e["data"].get("from")), ("to", e["data"].get("to"))):
            if value is None:
                continue
            if not isinstance(value, str) or not _WORD_RE.fullmatch(value):
                raise ValueError(f"an event's {name} is not a plain word")
            one[name] = value
        at = e.get("at")
        if at is not None and (isinstance(at, bool) or not isinstance(at, (int, float))):
            raise ValueError("an event's time is not a number")
        one["at"] = at
        later.append(one)
    out = {"questionEventSeen": seen_question, "events": later[:EVENTS_AFTER_MAX]}
    if len(later) > EVENTS_AFTER_MAX:
        out["notShown"] = len(later) - EVENTS_AFTER_MAX
    return out
