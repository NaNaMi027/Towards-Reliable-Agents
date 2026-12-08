# Evidence Desk

Evidence Desk answers questions about documents you select. Each answer links its claims to quoted passages in the source. A bank tariff illustrates why this matters. Two fees on the same row can apply to different accounts. Finding the page is the first step. The assistant also checks which entry supports the answer.

## Run locally

Use Python 3.10. The web interface is in Chinese. From the repository root, run these commands in PowerShell on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --index-url https://pypi.org/simple -r requirements-lock.txt
.\.venv\Scripts\python.exe serve.py
```

Open the local address printed in the terminal. The server starts at `http://127.0.0.1:8787` and tries the next port if that address is busy. Press Ctrl+C in the terminal to stop it. The Windows launcher `start.ps1` also sets up the environment and starts the server.

## Try a question

1. Click **导入文档** (Import documents) and choose `examples/warranty.txt`. Select the document in the left panel. The sample is a fictional camera warranty.
2. Ask **星河相机的保修期是多久？** (How long is the camera warranty?). Offline mode retrieves passages for inspection. The second paragraph states that the warranty lasts 24 months from purchase.
3. For a generated answer, open **API 设置** (API settings), enable **调用大模型**, and enter your provider's base URL, model ID and API key. The default base URL is `https://api.deepseek.com`. Use **测试连接** to test the connection and **应用** to apply the settings. Submit the question again.
4. Open **原文证据** (Source evidence) to read the quotation in context. **执行记录** (Execution record) shows which checks ran and where a request stopped.

The importer accepts PDF, TXT, Markdown, CSV, DOCX and XLSX files up to 30 MiB each. It keeps the original files and their indexes in `data/`. Set `DOCUMENT_QA_DATA` before startup to choose a different directory. Online mode sends the question and selected evidence to the configured provider. The browser keeps the API key in page memory until you reload or close the page.

## Follow-up questions

In online mode, keep the same documents selected and continue in the question box. If the assistant asks which currency applies, a short reply such as **Hong Kong dollars** can complete the previous question. You can correct a condition in the next message or start a new topic. The execution record shows the reconstructed question for a follow-up. Download the record to compare it with your original words.

The page sends up to six recent messages. Changing the document selection, applying model settings, clearing the conversation or refreshing the page starts a new context. Older indexes from the preceding release are rebuilt from the saved original on the first web question about that document.

The [Chinese change and experiment log](benchmarks/context-run/experiment-notes.md) includes the paired comparisons, remaining failures and reproduction steps.

## How it checks an answer

At import, the parser records where each passage came from. A PDF passage can refer to a physical page and rectangle. A spreadsheet entry can refer to a worksheet and cells. For a short document, the model can read all indexed passages. For a longer one, the assistant ranks relevant passages and includes the surrounding table when it can locate it.

The model proposes a claim and a quotation. The assistant checks that the passage exists, the quotation occurs in it and its numbers support the claim. For PDFs, **PDF 原页视觉核验** enables a separate reading of the cited page and enlarged regions. This sends images to the provider and requires an image-capable model. **测试图片读取** tests the configured model with an image. A final check assesses whether the evidence supports the answer and covers the question.

A result can ask for a missing detail, report insufficient evidence, flag an out-of-scope question or request manual review. For a review, open the available source link and check the row, heading or footnote that applies. Image-only PDFs may have little searchable text. Visual checking starts from retrieved evidence.

### When a charge is sent to review

With PDF visual verification enabled, the release check compares named columns and charging units with the independent page reading. A value seen under a neighbouring heading, an additional price supported only by an unlinked footnote, or a waiver missing an applicable surcharge condition can send the answer to review. In that case the page shows the source and withholds the candidate. A short non-PDF quotation can also trigger review if its explicit per-account or per-occurrence basis is missing from a quoted price. See the [precision evaluation and item-level results](benchmarks/context-run/precision-notes.md).

## Tests and command-line tools

Run the included regression tests from the repository root. They use local files and scripted model responses and require no API key.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The command-line tool shares the web app's document store. For example, these commands import the sample and inspect its indexed passages.

```powershell
.\.venv\Scripts\python.exe tools.py ingest examples/warranty.txt
.\.venv\Scripts\python.exe tools.py inspect
```

The [backend](app/) contains the parser, retrieval, answer checks and PDF rendering. The [web interface](web/) contains the HTML, JavaScript and styles. The bundled icons include their [Lucide licence](web/LUCIDE-LICENSE).

## Run the paired 100-question benchmark

The [question set](benchmarks/direct-100.json) contains 60 HSBC and 40 BEA questions. It includes 20 questions on irregular tables in the HSBC guide. Both scripts run all 100 by default.

| Script | What it tests | Default results directory |
|---|---|---|
| [direct_100.py](direct_100.py) | Upload the two original PDFs to DeepSeek and attach the matching file ID to each independent question | `artifacts/direct-100/<run>/` |
| [project_100.py](project_100.py) | Import both PDFs into a temporary index and ask the production assistant with its page checks enabled | `artifacts/project-100/<run>/` |

Run the scripts in PowerShell from the repository root after installing the dependencies.

```powershell
.\.venv\Scripts\python.exe direct_100.py
.\.venv\Scripts\python.exe project_100.py
```

Enter the DeepSeek API key at the hidden prompt and press Enter, or set `DEEPSEEK_API_KEY`. This is a paid online benchmark. A single project question can make several API calls. The scripts use the bundled PDFs under `benchmarks/pdfs` and validate both file hashes. `--count 80` selects the [original set](benchmarks/direct-80.json), and `--output` sets a new results directory. On the direct runner, `--pdf-dir` selects a directory with the same PDF editions. On the project runner, `--vision-model` selects a separate image-capable model.

Each run saves `results.json`, `results.csv` and one JSON record per question. Compare the outputs by question ID against the [reference answers and physical page numbers](benchmarks/reference-100.csv). The [Chinese evaluation report](benchmarks/run-100/report.md) links the paired scores and per-question records.

## Final report

[English report (PDF)](report/Report.pdf) and [LaTeX source](report/main.tex). The paper applies its unified scoring rubric to the 100 paired questions. The benchmark development notes retain their original scoring.
