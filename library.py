"""Daisy's library: checked notes the teaching team writes in library/*.md.

Each note is a section that starts with '## Heading'. Under the heading you may add
    keywords: ple, p7, grading, aggregate
    levels: primary, olevel
The always-on summary lives in teaching_method.md. This library is only looked at when a question
needs facts: lookup() returns the best matching notes (or nothing) and the server adds them to that
one question. Nothing here changes the cached main prompt, so it costs nothing when it is not used.
"""
import os, re

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library")
_CACHE = {"stamp": None, "chunks": []}
_STOP = set("the a an and or of to in on for with is are was were be been it its this that these those at by as from "
            "what which who how why when where do does did can could should would will you your me my i we they them "
            "please tell about give explain help need want know more some any not no yes if then than so very".split())


def _stem(w):
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


_NUM = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}
_ALIAS = {"maths": "mathematics", "math": "mathematics", "bio": "biology", "chem": "chemistry", "phy": "physics",
          "econs": "economics", "geo": "geography", "lit": "literature", "ent": "entrepreneurship", "agric": "agriculture"}


def _norm(text):
    """Makes 'Senior Five', 'S.5', 'form 5' all become s5, 'P.7' become p7, 'item one' become item1, 'maths' become mathematics."""
    t = (text or "").lower()
    n = r"(one|two|three|four|five|six|seven|eight|nine|[1-9])"
    t = re.sub(r"\b(?:senior|form|secondary|s)\.?\s*" + n + r"\b", lambda m: "s" + _NUM.get(m.group(1), m.group(1)), t)
    t = re.sub(r"\b(?:primary|p)\.?\s*" + n + r"\b", lambda m: "p" + _NUM.get(m.group(1), m.group(1)), t)
    t = re.sub(r"\b(item|term|unit|theme|paper|topic)\s*" + n + r"\b", lambda m: m.group(1) + _NUM.get(m.group(2), m.group(2)), t)
    return " ".join(_ALIAS.get(w, w) for w in re.findall(r"[a-z0-9]+", t))


def _tokens(text):
    return {_stem(w) for w in _norm(text).split() if w not in _STOP and len(w) > 1}



_INTENT = _tokens("topic topics term terms item items syllabus cover covered scheme unit units curriculum overview many")


def _load():
    try:
        names = sorted(n for n in os.listdir(_DIR) if n.endswith(".md") and not n.startswith("_"))
    except Exception:
        return []
    stamp = tuple((n, os.path.getmtime(os.path.join(_DIR, n))) for n in names)
    if stamp == _CACHE["stamp"]:
        return _CACHE["chunks"]
    chunks = []
    for n in names:
        try:
            with open(os.path.join(_DIR, n), "r", encoding="utf-8") as f:
                raw = f.read()
        except Exception:
            continue
        for part in re.split(r"(?m)^##\s+", raw)[1:]:
            lines = part.strip().split("\n")
            heading = lines[0].strip()
            kw, lv, body = "", "", []
            for ln in lines[1:]:
                low = ln.strip().lower()
                if low.startswith("keywords:") and not body:
                    kw = ln.split(":", 1)[1]
                elif low.startswith("levels:") and not body:
                    lv = ln.split(":", 1)[1]
                else:
                    body.append(ln)
            text = "\n".join(body).strip()
            if text:
                words = _norm(heading).split()
                ci = next((i for i, w in enumerate(words) if re.match(r"^[sp][1-7]$", w)), None)
                m = re.match(r"^(.*?)\s+[SsPp]\.?\s?\d", heading)
                chunks.append({"file": n, "heading": heading, "text": text,
                               "cls": words[ci] if ci is not None else None,
                               "subj": {_stem(w) for w in words[:ci]} if ci else set(),
                               "subject_name": (m.group(1).strip() if m else ""),
                               "kw": _tokens(kw), "head": _tokens(heading), "body": _tokens(text),
                               "levels": {x.strip().lower() for x in lv.split(",") if x.strip()}})
    _CACHE["stamp"], _CACHE["chunks"] = stamp, chunks
    return chunks


def lookup(question, level="", previous="", budget=5000, top=4, min_score=3):
    """Best matching library notes for this question, as one text block, or '' when nothing fits."""
    chunks = _load()
    if not chunks:
        return ""
    now, before = _tokens(question), _tokens(previous)
    asked = bool(re.search(r"\blibrary\b|check (your|the) notes|syllabus|official", (question or "").lower()))
    # Syllabus notes (subject + class in the heading) are only used when the question is about them.
    subj_vocab = set().union(*[c["subj"] for c in chunks if c["subj"]]) if chunks else set()
    q_subj = {t for t in now if t in subj_vocab}
    q_cls = {t for t in now if re.match(r"^[sp][1-7]$", t)}
    intent = bool(now & _INTENT)
    if q_cls and intent and not q_subj:
        names = sorted({c["subject_name"] for c in chunks if c["cls"] in q_cls and c["subject_name"]})
        if names:
            return ("LIBRARY NOTES for this question. The learner asked about the syllabus for " + ", ".join(sorted(q_cls)).upper() +
                    " but did not name a subject. Ask which subject they mean before listing topics. Subjects with checked notes: " +
                    ", ".join(names) + ". For any other subject say you do not have the checked topic list yet and point to the NCDC syllabus.")
    scored = []
    for c in chunks:
        if c["cls"]:                                   # a syllabus note
            if not (intent or (q_subj and q_cls) or asked):
                continue
            if q_subj and not ((c["subj"] | (c["kw"] & subj_vocab)) & q_subj):
                continue
            if q_cls and c["cls"] not in q_cls:
                continue
        s = 0
        for t in now:
            s += 3 if t in c["kw"] else 2 if t in c["head"] else 1 if t in c["body"] else 0
        for t in before - now:                       # a short follow-up borrows context from the last question
            s += 1 if t in c["kw"] or t in c["head"] else 0
        if s and level and level.lower() in c["levels"]:
            s += 1
        if s >= (1 if asked else min_score):
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    if scored:
        scored = [x for x in scored if x[0] >= scored[0][0] * 0.75]      # only notes about as relevant as the best one
    out, used = [], 0
    for s, c in scored[:top]:
        block = "[%s] %s\n%s" % (c["file"].replace(".md", ""), c["heading"], c["text"])
        if used + len(block) > budget and out:
            break
        out.append(block[:budget])
        used += len(block)
    if not out:
        return ""
    return ("LIBRARY NOTES for this question. These are checked facts written by the Daisy team. Use them as the source for any "
            "facts about exams, grading or syllabus. If they do not cover what was asked, say you are not sure and point to the "
            "official NCDC or UNEB pages instead of guessing. Use only the notes that answer the question and ignore the rest. Do not read the notes out word for word.\n\n" + "\n\n".join(out))
