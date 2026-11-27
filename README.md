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

## How it checks an answer

At import, the parser records where each passage came from. A PDF passage can refer to a physical page and rectangle. A spreadsheet entry can refer to a worksheet and cells. For a short document, the model can read all indexed passages. For a longer one, the assistant ranks relevant passages and includes the surrounding table when it can locate it.

The model proposes a claim and a quotation. The assistant checks that the passage exists, the quotation occurs in it and its numbers support the claim. For PDFs, **PDF 原页视觉核验** enables a separate reading of the cited page and enlarged regions. This sends images to the provider and requires an image-capable model. **测试图片读取** tests the configured model with an image. A final check assesses whether the evidence supports the answer and covers the question.

A result can ask for a missing detail, report insufficient evidence, flag an out-of-scope question or request manual review. For a review, open the available source link and check the row, heading or footnote that applies. Image-only PDFs may have little searchable text. Visual checking starts from retrieved evidence.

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

## Run the direct PDF baseline

The [question set](benchmarks/direct-80.json) contains all 80 English questions from the report. Each record gives the question ID, the question text and the source document (`H` for HSBC or `B` for BEA). The [Python runner](direct_80.py) sends each question and its original PDF directly to DeepSeek to reproduce the comparison baseline.

After completing the Windows setup above, run this command from the repository root.

```powershell
.\.venv\Scripts\python.exe direct_80.py
```

The script prompts for a DeepSeek API key or reads `DEEPSEEK_API_KEY`. The terminal hides the key as you type or paste it, so paste it once and press Enter even if the prompt looks blank. The script reads the bundled [HSBC tariff guide](benchmarks/pdfs/20231101-guide.pdf) and [Bank of East Asia tariff](benchmarks/pdfs/bea.pdf) by default. To use another copy of the same documents, pass its directory with `--pdf-dir`. It checks both file hashes before uploading them.

Each run uploads both PDFs to DeepSeek and makes 80 paid chat requests, 40 per bank, with up to four requests in parallel. Each question starts a fresh conversation with its PDF attached. The script uses the original English questions and prompt. DeepSeek may give different answers across runs, even with the same PDFs, questions and model settings. It bypasses the assistant's retrieval and verification steps. To use a different file-capable model, pass `--model MODEL_ID`.

Open `artifacts/direct-80/<run>/results.json` for the questions, replies, cited physical pages, durations and status counts. For a row-by-row view in a spreadsheet, open the adjacent `results.csv`. Each completed request also has its own JSON file. A technical error is recorded separately from a model refusal. The status counts describe model responses. Correctness and page accuracy require comparison with the reference answers.

## Run the same questions through Evidence Desk

From the repository root, run the [project benchmark](project_80.py) after installing the dependencies.

```powershell
.\.venv\Scripts\python.exe project_80.py
```

Enter your DeepSeek API key at the hidden prompt, or set `DEEPSEEK_API_KEY`. This is a paid online test. It imports the two bundled PDFs into a temporary index and asks the production assistant all [80 questions](benchmarks/direct-80.json), each with its own document and a fresh conversation. The assistant retrieves evidence, checks citations and numbers, reads cited PDF images where applicable, and checks whether its answer covers the question. One question can require several API calls. Use `--vision-model MODEL_ID` if your image model differs from your text model.

Results are saved under `artifacts/project-80/<run>/`. Compare `results.csv` with the direct baseline by question ID. Open an individual question's JSON file to inspect its evidence, visual checks and execution record. A review can include links for manual inspection. The CSV page column lists citations for released answers. The summary counts delivery states, while correctness requires checking the answer against the reference.

On 27 November 2026, the project runner released 49 answers and withheld 31 across the 80 questions. Checking the 49 answers against the references gave 47 complete answers and two incomplete answers. All 49 cited the required pages without extra pages. The original report recorded 51 complete, one wrong and 28 withheld. One difference concerns scoring: both runs omitted the per-account condition in G-022, which the original score sheet accepted.
