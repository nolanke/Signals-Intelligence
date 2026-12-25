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


def changes(first, text):
    """What was corrected: [(wrong words, right words)], the wrong ones in small letters."""
    a, b = first.split(), text.split()
    out = []
    for kind, i, j, k, n in difflib.SequenceMatcher(None, [low(w) for w in a], [low(w) for w in b], False).get_opcodes():
        if kind == "replace":
            out.append((tuple(low(w) for w in a[i:j]), " ".join(b[k:n]).strip(" .,;:?!")))
    return out


def find(words, phrase):
    """Where the phrase starts in a list of words in small letters."""
    n = len(phrase)
    return [i for i in range(len(words) - n + 1) if tuple(words[i:i + n]) == phrase]


def learn(pairs):
    """{wrong words: right words} from [(first, text)]: seen in two recordings, always put
    right the same way, never left alone by the user, and long enough to be no accident."""
    seen = collections.defaultdict(collections.Counter)
    for first, text in pairs:
        for wrong, right in set(changes(first, text)):
            seen[wrong][right] += 1
    kept = [[low(w) for w in text.split()] for _, text in pairs]
    rules = {}
    for wrong, right in seen.items():
        if len({low(r) for r in right}) != 1 or sum(right.values()) < TWICE or len(wrong) > 8:
            continue
        if len("".join(wrong)) < (6 if len(wrong) > 1 else 5) or any(find(k, wrong) for k in kept):
            continue
        rules[wrong] = right.most_common(1)[0][0]
    return rules


def apply(words, rules):
    """The words [[from, to, word], ...] with the rules applied, and how often that was."""
    small, out, i, n = [low(w[2]) for w in words], [], 0, 0
    longest = sorted(rules, key=len, reverse=True)
    while i < len(words):
        rule = next((r for r in longest if tuple(small[i:i + len(r)]) == r), None)
        if not rule:
            out.append(words[i])
            i += 1
            continue
        new, t0, t1 = rules[rule].split(), words[i][0], words[i + len(rule) - 1][1]
        end = re.search(r"[.,;:?!]*$", words[i + len(rule) - 1][2]).group()
        for k, w in enumerate(new):
            out.append([round(t0 + (t1 - t0) * k / len(new), 2), round(t0 + (t1 - t0) * (k + 1) / len(new), 2), w + (end if k == len(new) - 1 else "")])
        i, n = i + len(rule), n + 1
    return out, n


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
    """Words wrong, missing or too many (edit distance)."""
    a, b = [low(w) for w in got.split() if low(w)], [low(w) for w in want.split() if low(w)]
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
        n.update(list(dict.fromkeys(w.strip(" .,;:?!") for w in text.split() if w[:1].isupper() and len(low(w)) > 2 and low(w) not in had)))
    return ", ".join(w for w, _ in n.most_common(40))


def main():
    import transcribe as T
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "")
    lessons = Lessons(os.environ.get("RADIO_LOG") or os.path.join(base, "C6472-radio"))
    keys = sorted(lessons.pairs)
    print("%d corrected recordings, %d phrases learnt: %s" % (len(keys), len(lessons.rules),
          "; ".join("%s -> %s" % (" ".join(a), b) for a, b in lessons.rules.items()) or "none"), flush=True)
    if len(keys) < LEAST:
        return print("%d are needed to measure whether telling Whisper names helps." % LEAST)
    model = T.WhisperModel(os.path.join(base, "C6472-whisper", "small.en"), device="cpu", compute_type="int8", cpu_threads=1)
    total, before, after = 0, 0, 0
    for half in (0, 1):
        told = names([lessons.pairs[k] for k in keys[1 - half::2]])
        for k in keys[half::2]:
            wav, text = os.path.join(lessons.folder, k + ".wav"), lessons.pairs[k][1]
            total += len(text.split())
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
