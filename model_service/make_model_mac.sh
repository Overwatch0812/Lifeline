#!/bin/bash
# ONE command for Adnan (Mac): turns distil labs' model.tar into lifeline-lora.gguf and tests it.
#   bash model_service/make_model_mac.sh ~/Downloads/model.tar
# Result: ~/lifeline-model/lifeline-lora.gguf  -> send this ONE file to Sahil (Google Drive / USB stick).
# Needs internet (downloads llama.cpp tools and, for the test, the base Gemma 4 E2B model ~5 GB).
set -e
MODEL_TAR="${1:-$HOME/Downloads/model.tar}"
BASE_HF="${BASE_HF:-ggml-org/gemma-4-E2B-it-GGUF:Q8_0}"     # override: BASE_HF=other/repo:Q8_0 bash ...
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$HOME/lifeline-model"

echo "== 1/5 unpack $MODEL_TAR"
[ -f "$MODEL_TAR" ] || { echo "model.tar not found at $MODEL_TAR. Give the path: bash $0 /path/to/model.tar"; exit 1; }
mkdir -p "$OUT" && cd "$OUT" && tar -xf "$MODEL_TAR"
[ -d model-adapter ] || { echo "No model-adapter folder inside the tar. Send Claude: ls $OUT"; exit 1; }

echo "== copy the system prompt this model was trained with into model_service/trained_system_prompt.txt"
python3 - "$OUT/model_client.py" "$REPO/model_service/trained_system_prompt.txt" <<'PY'
import ast, sys
src = open(sys.argv[1], encoding="utf-8").read()
line = next(l for l in src.splitlines() if l.startswith("DEFAULT_CONVERSATION = "))
conv = ast.literal_eval(line.split("=", 1)[1].strip())
open(sys.argv[2], "w", encoding="utf-8").write(conv[0]["content"])
print("   system prompt saved (" + str(len(conv[0]["content"])) + " characters)")
PY
[ -f lifeline-lora.gguf ] && mv lifeline-lora.gguf lifeline-lora.previous.gguf && echo "   old model kept as lifeline-lora.previous.gguf"

echo "== 2/5 llama.cpp"
command -v llama-server >/dev/null || brew install llama.cpp
[ -d "$HOME/llama.cpp-src" ] || git clone --depth 1 https://github.com/ggml-org/llama.cpp "$HOME/llama.cpp-src"

echo "== 3/5 converter (Python packages, a few minutes the first time)"
[ -d "$HOME/llama-venv" ] || python3 -m venv "$HOME/llama-venv"
source "$HOME/llama-venv/bin/activate"
pip install -q -r "$HOME/llama.cpp-src/requirements/requirements-convert_lora_to_gguf.txt"

echo "== 4/5 convert adapter -> lifeline-lora.gguf"
if ! python "$HOME/llama.cpp-src/convert_lora_to_gguf.py" model-adapter --base-model-id google/gemma-4-E2B-it \
       --outtype f16 --outfile lifeline-lora.gguf; then
  echo
  echo "Conversion failed. If it mentions Hugging Face / 401 / gated: open huggingface.co/google/gemma-4-E2B-it,"
  echo "accept the licence, create a token (Settings > Access Tokens), run:  pip install huggingface_hub && hf auth login"
  echo "then run this script again. Otherwise send Claude the last 20 lines."
  exit 1
fi
deactivate
ls -lh lifeline-lora.gguf

echo "== 5/5 test: base Gemma + our adapter in llama-server (downloads the base model the first time)"
llama-server -hf "$BASE_HF" --lora lifeline-lora.gguf --port 8081 --jinja -c 4096 > llama-server.log 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT
for i in $(seq 1 600); do
  curl -sf http://127.0.0.1:8081/health >/dev/null 2>&1 && break
  kill -0 $PID 2>/dev/null || { echo "llama-server stopped. Last lines:"; tail -20 llama-server.log
    echo "If the repo name is wrong: search huggingface.co for 'gemma-4-E2B-it GGUF' and run again with BASE_HF=<repo>:Q8_0"; exit 1; }
  sleep 1
done
cd "$REPO"
python3 model_service/lifeline_model.py "hilfe wasser im keller 3 personen oma kann nicht laufen"
python3 model_service/lifeline_model.py "boat flipped 5 people in the water only 2 have vests"
echo
echo "DONE. Send this file to Sahil:  $OUT/lifeline-lora.gguf"
echo "AND push the updated system prompt:  git add model_service/trained_system_prompt.txt && git commit -m 'model prompt' && git push"
echo "Tell him the base model name you used: $BASE_HF"
