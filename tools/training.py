"""Learns from the texts the user has corrected on the page.

Every corrected recording is copied to the folder "training" beside the recordings, with
Whisper's text and the user's. These copies stay until the user deletes them; nothing
leaves this PC.

1. Phrases that Whisper got wrong in the same way in two corrected recordings are put right
   in new texts (class Lessons). Whisper's own text stays in the file, under "first".
2. Words it does not know, names of people and places, can be told to it beforehand. That
   helps some recordings and harms others, so it is measured first, with words from one half
   of the corrected recordings on the other half, and used only if it makes fewer mistakes:

  %LOCALAPPDATA%\\C6472-whisper\\venv\\Scripts\\python.exe tools/training.py

That takes a few minutes, needs LEAST corrected recordings, and writes words.json there.
Restart the dashboard after it."""
import collections, difflib, json, os, re, shutil, sys, threading

LEAST, TWICE = 30, 2


def low(w):
    return re.sub(r"\W", "", w).lower()


def units(words):
    """[(key, from, to)]: the words in small letters, with a callsign given letter by letter
    as one, however it is written: "T -I -2 -M -O -G", "T-I-2-M-O-G" and "TI2MOG" are ti2mog."""
    out = []                                                # [key, from, to, letter by letter]
    for i, w in enumerate(words):
        one = bool(re.fullmatch(r"\W*\w(\W+\w)*\W*", w)) and "_" not in w
        if out and out[-1][3] and one and words[i - 1][-1:] not in ",;:?!":
            out[-1][0] += low(w)
            out[-1][2] = i + 1
        else:
            out.append([low(w), i, i + 1, one])
    return [tuple(u[:3]) for u in out if u[0]]


def keys(text):
    return [u[0] for u in units(text.split())]


def changes(first, text):
    """What was corrected: [(wrong units, right words)]."""
    b = text.split()
    ub, out = units(b), []
    ka, kb = keys(first), [u[0] for u in ub]
    for kind, i, j, k, n in difflib.SequenceMatcher(None, ka, kb, False).get_opcodes():
        if kind == "replace":
            out.append((tuple(ka[i:j]), " ".join(b[ub[k][1]:ub[n - 1][2]]).strip(" .,;:?!")))
    return out


def find(words, phrase):
    """Where the phrase starts in a list of words in small letters."""
    n = len(phrase)
    return [i for i in range(len(words) - n + 1) if tuple(words[i:i + n]) == phrase]


def learn(pairs):
    """{wrong units: right words} from [(first, text)]: put right in the same way in two
    recordings and in at least 3 of 4, never left alone by the user, and long enough to be no accident."""
    seen = collections.defaultdict(collections.Counter)
    for first, text in pairs:
        for wrong, right in set(changes(first, text)):
            seen[wrong][right] += 1
    kept = [keys(text) for _, text in pairs]
    rules = {}
    for wrong, right in seen.items():
        same = collections.Counter()
        for r, n in right.items():
            same["".join(keys(r))] += n
        best, n = same.most_common(1)[0]
        if n < TWICE or n < 0.75 * sum(right.values()) or len(wrong) > 8:
            continue
        if len("".join(wrong)) < (6 if len(wrong) > 1 else 5) or any(find(k, wrong) for k in kept):
            continue
        rules[wrong] = next(r for r, _ in right.most_common() if "".join(keys(r)) == best)
    return rules


def apply(words, rules):
    """The words [[from, to, word], ...] with the rules applied, and how often that was."""
    all_, out, i, n, at = units([w[2] for w in words]), [], 0, 0, 0       # at: words done
    longest = sorted(rules, key=len, reverse=True)
    while i < len(all_):
        rule = next((r for r in longest if tuple(u[0] for u in all_[i:i + len(r)]) == r), None)
        if not rule:
            i += 1
            continue
        a, b = all_[i][1], all_[i + len(rule) - 1][2]
        out += words[at:a]
        at = b
        new, t0, t1 = rules[rule].split(), words[a][0], words[b - 1][1]
        end = re.search(r"[.,;:?!]*$", words[b - 1][2]).group()
        for k, w in enumerate(new):
            out.append([round(t0 + (t1 - t0) * k / len(new), 2), round(t0 + (t1 - t0) * (k + 1) / len(new), 2), w + (end if k == len(new) - 1 else "")])
        i, n = i + len(rule), n + 1
    return out + words[at:], n


class Lessons:
    def __init__(self, folder):
        self.folder, self.lock, self.pairs = os.path.join(folder, "training"), threading.Lock(), {}
        for name in os.listdir(self.folder) if os.path.isdir(self.folder) else ():
            if name.endswith(".json") and name != "words.json":
                try:
                    with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                        t = json.load(f)
                    self.pairs[t["id"]] = (t["first"], t["text"])
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        self.rules = learn(list(self.pairs.values()))

    def keep(self, key, wav, first, text):
        """A new correction; text None: the user took it back. A failure is not fatal."""
        to = os.path.join(self.folder, key)
        try:
            if text is None:
                for x in (to + ".json", to + ".wav"):
                    if os.path.exists(x):
                        os.remove(x)
            else:
                os.makedirs(self.folder, exist_ok=True)
                shutil.copyfile(wav, to + ".wav")
                with open(to + ".json.new", "w", encoding="utf-8") as f:
                    json.dump({"id": key, "first": first, "text": text}, f, ensure_ascii=False)
                os.replace(to + ".json.new", to + ".json")
        except OSError as e:
            print("Could not keep the correction for training: %s" % e, file=sys.stderr)
            return
        with self.lock:
            self.pairs.pop(key, None)
            if text is not None:
                self.pairs[key] = (first, text)
            self.rules = learn(list(self.pairs.values()))

    def improve(self, t):
        """Whisper's result with what was learnt; the same object if there is nothing."""
        with self.lock:
            rules = self.rules
        words, n = apply(t["words"], rules)
        if not n:
            return t
        return {"text": " ".join(w[2] for w in words), "words": words, "learned": n, "first": {"text": t["text"], "words": t["words"]}}


def errors(got, want):
    """Words wrong, missing or too many (edit distance). A callsign in letters is one word."""
    a, b = keys(got), keys(want)
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        old, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            old, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, old + (x != y))
    return row[-1]


def names(pairs):
    """Words with a capital that Whisper missed, the most frequent first."""
    n = collections.Counter()
    for first, text in pairs:
        had = {low(w) for w in first.split()}
        n.update(list(dict.fromkeys(w.strip(" .,;:?!") for w in text.split() if w[:1].isupper() and len(low(w)) > 2 and not re.search("[0-9]", w) and low(w) not in had)))
    return ", ".join(w for w, _ in n.most_common(40))


def main():
    import transcribe as T
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "")
    lessons = Lessons(os.environ.get("RADIO_LOG") or os.path.join(base, "C6472-radio"))
    ids = sorted(lessons.pairs)
    print("%d corrected recordings, %d phrases learnt: %s" % (len(ids), len(lessons.rules),
          "; ".join("%s -> %s" % (" ".join(a), b) for a, b in lessons.rules.items()) or "none"), flush=True)
    if len(ids) < LEAST:
        return print("%d are needed to measure whether telling Whisper names helps." % LEAST)
    model = T.WhisperModel(os.path.join(base, "C6472-whisper", "small.en"), device="cpu", compute_type="int8", cpu_threads=1)
    total, before, after = 0, 0, 0
    for half in (0, 1):
        told = names([lessons.pairs[k] for k in ids[1 - half::2]])
        for k in ids[half::2]:
            wav, text = os.path.join(lessons.folder, k + ".wav"), lessons.pairs[k][1]
            total += len(keys(text))
            before += errors(T.transcribe(model, wav)["text"], text)
            after += errors(T.transcribe(model, wav, told)["text"], text)
    better = after < 0.97 * before
    print("%d words. Wrong without the names: %d, with them: %d. %s" % (total, before, after, "They are used from now on." if better else "They are not used."))
    path = os.path.join(lessons.folder, "words.json")
    if better:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(names(list(lessons.pairs.values())), f, ensure_ascii=False)
    elif os.path.exists(path):
        os.remove(path)


if __name__ == "__main__":
    main()
