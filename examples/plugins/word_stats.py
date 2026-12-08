# word-stats: counts words, sentences and the most common words in a text.
# Input:  {"text": "..."}  or just a string.   Optional: {"text": "...", "top": 5}
# Output: {"words": ..., "unique_words": ..., "sentences": ..., "avg_word_length": ..., "top_words": [[word, n], ...]}
import re
from collections import Counter

data = INPUT if isinstance(INPUT, dict) else {"text": INPUT or ""}
text = str(data.get("text", ""))
top = int(data.get("top", 5))

words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.lower())  # letters in any script (Latin, Arabic, ...)
sentences = [s for s in re.split(r"[.!?؟]+", text) if s.strip()]

output({
    "words": len(words),
    "unique_words": len(set(words)),
    "sentences": len(sentences),
    "avg_word_length": round(sum(map(len, words)) / len(words), 2) if words else 0,
    "top_words": Counter(words).most_common(top),
})
