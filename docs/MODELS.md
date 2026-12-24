# Models, memory and fine-tuning

## How a model is chosen

At start the app reads the graphics memory and the main memory, and takes the largest answer model in `models/llm` that fits together with the search models. It also sets the context size, the number of passages and the batch sizes. The Models page shows the result, and the Settings page can override each value.

| Graphics memory | Suggested answer model | Suggested search model |
| --- | --- | --- |
| none, 6 GB | Qwen3.5-4B Q4_K_M | Qwen3-Embedding-0.6B |
| 8 GB | Qwen3.5-4B UD-Q6_K_XL | Qwen3-Embedding-0.6B |
| 10 GB | Qwen3.5-9B Q4_K_M | Qwen3-Embedding-0.6B |
| 12 GB | Qwen3.5-9B UD-Q5_K_XL | Qwen3-Embedding-0.6B |
| 16 GB | Qwen3.5-9B Q8_0 | Qwen3-Embedding-4B Q4_K_M |
| 24 GB | Qwen3.8-27B UD-Q4_K_S | Qwen3-Embedding-4B Q4_K_M |
| 32 GB | Qwen3.8-27B UD-Q5_K_XL | Qwen3-Embedding-4B Q8_0 |
| 48 GB | Qwen3.8-27B UD-Q8_K_XL | Qwen3-Embedding-4B Q8_0 |

The table is stored in `superrag/catalog.yaml`, where you can edit it. Memory needs are estimates from the file sizes. Use **Measure speed** on the Models page to see the real speed.

The offline package holds the 9B answer model for 12 GB cards and the 4B model for smaller cards and for training.

## Add or replace a model

1. Download a GGUF file on a computer with internet.
2. Copy it to `models/llm`, `models/embedding` or `models/reranker`. A model split into several files stays split: copy all parts.
3. Press **Check again** on the Models page. Choose the model there, or leave the choice automatic.

A new search model re-indexes your documents, which can take a while. Very new models may need a newer model runner: replace the files in `runtime/cuda` with a current Windows CUDA release of llama.cpp.

## What fine-tuning changes

| | Search model | Answer model |
| --- | --- | --- |
| Learns | which passage belongs to which question | the style and form of your approved answers |
| Result | a new search model file | a small adapter file on top of the original |
| Folder for training | `models/finetune/Qwen3-Embedding-0.6B` | `models/finetune/Qwen3.5-4B` |
| Examples | 200 or more, at least 20 | 200 or more, at least 20 |

Start with the search model. New facts do not need training: add the document on the Data page instead.

- About 15% of the examples are never trained on. The scores before and after come from those.
- An adapter works only with the model it was trained for. On a 12 GB card that is the 4B model, so choosing the adapter also switches the answers to the 4B model. Compare its answers with the 9B model before you keep it.
- To train another model, copy its original folder from Hugging Face (`config.json`, `*.safetensors`, tokenizer files) into `models/finetune`, and its GGUF file into `models/llm`.
- While a model trains, questions pause, because both need the graphics card.
- If memory runs out, lower **Longest example** or **LoRA rank** on the Settings page.
