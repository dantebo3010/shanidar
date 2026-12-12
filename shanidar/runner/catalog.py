"""What the Shanidar model runner may download, pinned: llama.cpp's own llama-server builds (MIT licence) and
GGUF model files from Hugging Face. Every file has a fixed revision and its sha256, so a download is either
exactly this file or it is refused. To add a model: pin a repo commit, and take the sha256 and size of each
file from Hugging Face (a HEAD request on .../resolve/<commit>/<file> returns X-Linked-Etag and X-Linked-Size).
"""

# ---------- llama.cpp (https://github.com/ggml-org/llama.cpp, MIT) ----------
# b12809, 2026-11-27: the first build after the v1.1.0 release, pinned at about two weeks old on purpose.
LLAMA_TAG = "b12809"
LLAMA_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}/"
# (os, backend) -> archives to unpack together. CUDA on Windows needs the separate CUDA runtime archive.
LLAMA_BUILDS = {
    ("windows", "cuda"): [
        ("llama-b12809-bin-win-cuda-12.4-x64.zip", 370203562,
         "1778bfe12d2b3eaefce596ff7ac41d0964e15623da34bd5ed560da801c7bb972"),
        ("cudart-llama-bin-win-cuda-12.4-x64.zip", 391443627,
         "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6")],
    ("windows", "vulkan"): [("llama-b12809-bin-win-vulkan-x64.zip", 39301601,
                             "bf0db7b09a008d7529173ca997b33182025f4ce31e371c6078c61fd5f956012c")],
    ("windows", "cpu"): [("llama-b12809-bin-win-cpu-x64.zip", 25324758,
                          "cd37b60da89f00721b4fdfac697cafccbf6c077f5e5ce83d014741e0db92acf3")],
    ("linux", "cuda"): [("llama-b12809-bin-ubuntu-cuda-12.8-x64.tar.gz", 227286458,
                         "c09be3e3852a0d07214e87912ef9514a82ac7378257ec8a87a484519bee55bbd")],
    ("linux", "vulkan"): [("llama-b12809-bin-ubuntu-vulkan-x64.tar.gz", 37260945,
                           "03ab032fe31024c87e59df146548f2305f1a470597ded735581fc1c630f012a5")],
    ("linux", "cpu"): [("llama-b12809-bin-ubuntu-x64.tar.gz", 23465468,
                        "398fc84118cde9074557b03c312b48c4df466fa1a509385991385e09714000bb")],
    ("darwin-arm64", "metal"): [("llama-b12809-bin-macos-arm64.tar.gz", 16894812,
                                 "ff05fb893855a926cc5a5f5c049b741a6196261133493ef14698d2604e3b7df5")],
    ("darwin-x64", "cpu"): [("llama-b12809-bin-macos-x64.tar.gz", 12623367,
                             "3393072840dd7e3aae33f0b5eb021da2356109373aa603c69bb1508c374e241c")],
}

# ---------- models ----------
HF = "https://huggingface.co/"


def _f(path, size, sha256, role="model"):
    return {"path": path, "size": size, "sha256": sha256, "role": role}


# name -> where it comes from and what it can do. "caps" uses Ollama's words so the scheduler needs no change.
MODELS = {
    "gemma3:4b": {
        "repo": "ggml-org/gemma-3-4b-it-GGUF", "revision": "d0976223747697cb51e056d85c532013931fe52e",
        "files": [_f("gemma-3-4b-it-Q4_K_M.gguf", 2489757856,
                     "882e8d2db44dc554fb0ea5077cb7e4bc49e7342a1f0da57901c0802ea21a0863"),
                  _f("mmproj-model-f16.gguf", 851251104,
                     "8c0fb064b019a6972856aaae2c7e4792858af3ca4561be2dbf649123ba6c40cb", "mmproj")],
        "caps": ["completion", "vision"], "license": "Gemma Terms of Use"},
    "llama3.1:8b": {
        "repo": "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF", "revision": "bf5b95e96dac0462e2a09145ec66cae9a3f12067",
        "files": [_f("Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf", 4920739232,
                     "7b064f5842bf9532c91456deda288a1b672397a54fa729aa665952863033557c")],
        "caps": ["completion", "tools"], "license": "Llama 3.1 Community License"},
    "qwen2.5-coder:7b": {
        "repo": "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF", "revision": "13fb94bfda8c8cf22497dc57b78f391a9acb426a",
        "files": [_f("qwen2.5-coder-7b-instruct-q4_k_m.gguf", 4683073536,
                     "509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c")],
        "caps": ["completion", "tools"], "license": "Apache-2.0"},
    "qwen2.5:7b": {  # the default agent model: the local model with the cleanest tool use in our tests
        "repo": "bartowski/Qwen2.5-7B-Instruct-GGUF", "revision": "8911e8a47f92bac19d6f5c64a2e2095bd2f7d031",
        "files": [_f("Qwen2.5-7B-Instruct-Q4_K_M.gguf", 4683074240,
                     "65b8fcd92af6b4fefa935c625d1ac27ea29dcb6ee14589c55a8f115ceaaa1423")],
        "caps": ["completion", "tools"], "license": "Apache-2.0"},
    "qwen3:4b": {
        "repo": "Qwen/Qwen3-4B-GGUF", "revision": "bc640142c66e1fdd12af0bd68f40445458f3869b",
        "files": [_f("Qwen3-4B-Q4_K_M.gguf", 2497280256,
                     "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5")],
        "caps": ["completion", "tools", "thinking"], "license": "Apache-2.0"},
    "smollm2:135m": {
        "repo": "bartowski/SmolLM2-135M-Instruct-GGUF", "revision": "09816acd5d99df7be770d85ea30822623dab342c",
        "files": [_f("SmolLM2-135M-Instruct-Q8_0.gguf", 144811360,
                     "5a1395716f7913741cc51d98581b9b1228d80987a9f7d3664106742eb06bba83")],
        "caps": ["completion"], "license": "Apache-2.0"},
    "all-minilm": {
        "repo": "second-state/All-MiniLM-L6-v2-Embedding-GGUF", "revision": "544f204f2eaa2d71361ffc74d6df7170285b286a",
        "files": [_f("all-MiniLM-L6-v2-Q8_0.gguf", 25008064,
                     "263215c3cadd6e16740741a7624ab4cbb6c8e777688bd5331ecfbf5681c2f8ed")],
        "caps": ["embedding"], "license": "Apache-2.0"},
}


def canonical(name: str) -> str:
    """'gemma3:4b' stays; 'all-minilm:latest' -> 'all-minilm' (the catalogue's names have no ':latest')."""
    n = name.strip()
    return n[:-7] if n.endswith(":latest") and n[:-7] in MODELS else n


def url(model: dict, file: dict) -> str:
    return f"{HF}{model['repo']}/resolve/{model['revision']}/{file['path']}"
