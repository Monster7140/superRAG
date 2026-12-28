# SuperRAG

Ask questions about your own files and get answers with their sources, on your own computer, without internet.

SuperRAG reads PDFs, spreadsheets, Office files, web pages and pictures, searches them in many languages, and writes answers only from what it finds. It comes as a Windows desktop app and as a web page. Both use the same data.

## What it does

- **Reads work files.** PDF (with tables, columns and scanned pages), Excel, CSV, Word, PowerPoint, OpenDocument, RTF, HTML, Markdown, text, JSON, XML, e-mail, code and pictures.
- **Answers only from your documents.** Every statement names its source, and a list of the source files stands below each answer. If the documents do not contain the answer, it says so. Numbers that do not appear in the sources are marked.
- **Calculates over spreadsheets.** Totals, counts and averages come from a real query over all rows, not from a guess. The query is shown.
- **Works in many languages.** The question and the documents can be in different languages.
- **Adjusts to the computer.** It measures the graphics card and memory, chooses the best model that fits, and sets the rest. Every value can be changed on the Settings page.
- **Learns your work.** The Fine-tune page writes training examples from your documents, trains, and shows the scores before and after.
- **Stays offline.** The app makes no connection to the internet. By default the web page is reachable only from the same computer.

## Install on Windows

You need Windows 10 or 11 (64 bit), 16 GB of memory and about 45 GB of free space. An NVIDIA card with 6 GB or more is recommended. It also runs without one, but slowly.

**[Download SuperRAG for Windows](https://github.com/Monster7140/superRAG/releases/latest/download/Get-SuperRAG.bat)** (complete, about 9.5 GB, Windows 10 or 11, 64 bit)

1. Save this small file on a drive with about 25 GB free, and open it. It downloads all parts, unpacks them and checks them. If the connection breaks, open it again and it continues.
2. If Windows warns about an unknown publisher, choose **More info**, then **Run anyway**.
3. Open `SuperRAG.exe` in `SuperRAG-download\SuperRAG` for the desktop app, or `Start-Web.bat` for the web page (http://127.0.0.1:8765).

**By hand instead:** put these files into one folder and open `Unpack.bat`:
[part 1](https://github.com/Monster7140/superRAG/releases/latest/download/SuperRAG-part-01.zip),
[part 2](https://github.com/Monster7140/superRAG/releases/latest/download/SuperRAG-part-02.zip),
[part 3](https://github.com/Monster7140/superRAG/releases/latest/download/SuperRAG-part-03.zip),
[part 4](https://github.com/Monster7140/superRAG/releases/latest/download/SuperRAG-part-04.zip),
[part 5](https://github.com/Monster7140/superRAG/releases/latest/download/SuperRAG-part-05.zip),
[Unpack.bat](https://github.com/Monster7140/superRAG/releases/latest/download/Unpack.bat).

**Update an older copy:** close SuperRAG, unpack [SuperRAG-update.zip](https://github.com/Monster7140/superRAG/releases/latest/download/SuperRAG-update.zip) into the `SuperRAG` folder and replace the files. Your data, settings and models stay.

The download holds the app, Python 3.11 with all packages, NVIDIA support, and the Qwen3.5-9B answer model with the search models. Only the fine-tuning parts are missing. To add them, open `Download-Models.bat` once with internet and choose 1 (about 17 GB).

The finished folder works without internet, and you can copy it to a computer that has never been online.

To build the whole folder yourself from this repository, run `python scripts/make_package.py` on any computer with internet.

### Use your own Python 3.11 instead

The `wheels` folder holds all packages as files, so these also work without internet. Rename or delete the `python` folder afterwards, so that your own Python is used.

| Goal | Open |
| --- | --- |
| Install into your Python 3.11, without a virtual environment | `scripts\install-packages.bat` |
| Create a virtual environment in `.venv` | `scripts\create-venv.bat` |
| Add the fine-tuning packages | `scripts\install-finetune.bat` |

By hand, the first one is `py -3.11 -m pip install --no-index --find-links wheels -r requirements.txt`.

## First steps

1. **Data page:** drop files or whole folders into the window. Datasets keep subjects apart, and a question can be limited to one dataset.
2. **Ask page:** ask. Click a source number to read the passage.
3. Mark good answers as correct. They become training examples.

## Fine-tune

1. Press **Write examples**. Check the list, and correct or remove what is wrong. 200 or more examples give useful results.
2. Press **Train search model**. This usually helps most, and it fits on a 12 GB card.
3. Compare the scores before and after, and press **Use this model** if it is better.

Your original models are never changed, and **Go back to the original models** undoes the switch. Details and limits: [docs/MODELS.md](docs/MODELS.md).

## Change models

Copy a `.gguf` file into the matching folder and press **Check again** on the Models page:

```
models/llm          writes the answers
models/embedding    finds passages by meaning
models/reranker     orders the best matches
models/finetune     original model folders for training
```

The Models page also suggests models for stronger cards.

## Where things are

| Path | Content |
| --- | --- |
| `data/` | Your documents, index, chats, settings and training runs. Copy this folder to make a backup. |
| `superrag/` | The program (Python) and the web page |
| `desktop/` | The desktop app (Qt 5.7, C++) |
| `scripts/` | Installers and build scripts |

## Privacy and safety

- The web page has no password. If you set the address to `0.0.0.0` on the Settings page, everyone in your network can read your documents.
- Spreadsheet queries can only read. They cannot change data or reach other files.
- Answers can still be wrong. Check the source before you rely on one.

## Develop

```
pip install -r requirements.txt pytest reportlab
python -m pytest
python -m superrag
```

The desktop app opens in Qt Creator with `desktop/SuperRAG.pro` (Qt 5.7 or a newer Qt 5, MinGW). `scripts/build-desktop-linux.sh` builds the single-file version. Licences of the parts: [THIRD_PARTY.md](THIRD_PARTY.md).

To publish a new download, open **Actions**, choose **Build the download** and press **Run workflow**. It runs the tests, builds and checks the complete folder, and attaches the files to a release.
