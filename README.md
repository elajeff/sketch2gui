# Sketch2GUI

Draw a rough interface with the mouse and get an editable layout and a runnable PySide6 app out of it.

Built with Python and PySide6 (Qt), with optional local OCR through PaddleOCR. The sketch canvas, the live preview, saved projects and the code generator all share one design model, so an edit in one place shows up everywhere straight away.

![A sign-in form drawn on the canvas, interpreted into a panel, two text fields, a ticked checkbox and a button, tidied up and exported as a running PySide6 window](docs/images/demo.gif)

PaddleOCR reads the handwriting, **Tidy up** lines up the fields, and the last part is the exported app running.

## What it does

- Turns freehand strokes into components: panels, buttons, text fields, checkboxes, tables, lines and ellipses. Guesses it isn't sure about are marked for review, and you can accept or change them.
- Optional OCR reads short English text. Words inside a shape (for example "Search" or "Email") help decide what the shape is, words in a table fill its cells, and words outside a shape become labels.
- Component tools for drawing a button, text field, label, table, chart and more directly, when you already know what you want.
- Edit anything afterwards: change its type, label, placeholder, dropdown choices, table cells or chart values, tick a checkbox, and move, resize, duplicate, align or multi-select it. **Tidy up** lines up components you drew nearly in line. Undo and redo work across edits.
- Exports a standalone PySide6 window that looks like the preview, with real widgets, the table data, line charts and any freehand strokes kept as drawings. A text field with "password" in its placeholder hides what you type.
- Put radio buttons in separate panels to give each set of choices its own group in the exported window.
- Dragging a panel moves the components inside it too, and dragging one of several selected components moves them all.
- Saves and opens projects as JSON.

## How recognition works

A first pass uses plain geometry rules: whether a stroke is closed, how straight it is, its size and proportions, and what it contains. You can draw a box in as many strokes as you like, and corners and circles don't have to close exactly. A box with ruled lines inside becomes a table, a wide empty box a text field, a box with one line of writing a button, a wide box with a word at its left a text field with that hint, and a box with several things in it a panel. With OCR on, a small square with writing to its right becomes a checkbox, ticked if you drew something in the square. A rectangle can still mean several things, so the component tools and the properties panel are part of the normal workflow rather than a fallback.

OCR helps with the text; it doesn't understand a whole interface. [docs/ocr-evaluation.md](docs/ocr-evaluation.md) compares the OCR setups that were tried and explains why PaddleOCR was chosen.

## Running it

Download the Windows ZIP from the [latest release](https://github.com/elajeff/sketch2gui/releases/latest), extract it and run `Sketch2GUI.exe`. You don't need Python. The ZIP is about 280 MB because it includes the OCR runtime; the OCR model downloads the first time you use it. The build isn't signed, so Windows may warn you the first time you open it.

### From source

You need Windows and 64-bit Python 3.13. Double-click `run.bat`: it creates `.venv`, installs the app and the PaddleOCR dependencies and starts it. The first setup can take a few minutes because the OCR runtime is large, and the OCR model downloads the first time you use it.

Or from PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-ocr-paddle.txt
.\.venv\Scripts\python.exe -m sketch2gui
```

Pick **PaddleOCR · English** or **OCR off (geometry only)** next to **Interpret sketch**. An experimental TrOCR adapter is available for development with `requirements-ocr-trocr.txt`; it isn't part of the Windows build.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests cover the geometry rules, the design model, layout tidying, code generation, OCR parsing and preprocessing, and the main window's editing workflows. The PaddleOCR adapter is tested against a stand-in model, so the tests need no OCR download.

## Building the Windows app

```powershell
powershell -ExecutionPolicy Bypass -File .\release_windows.ps1
```

This builds `dist\Sketch2GUI` with PyInstaller and packages it as a ZIP with a SHA-256 checksum. Keep the folder together with `Sketch2GUI.exe`; the OCR model isn't bundled and downloads on first use. GitHub Actions runs the tests on pull requests, and on `main` also builds the app on Windows with `build_windows.bat`.

## Project layout

| Path | Contents |
| --- | --- |
| `sketch2gui/` | The app: design model, geometry recognition, layout tidying, code generator, OCR adapters and UI |
| `tests/` | Unit and GUI tests |
| `tools/ocr/` | Scripts for preparing OCR samples and comparing engines |
| `docs/` | OCR evaluation notes |
| `run.bat`, `build_windows.bat`, `release_windows.ps1` | Run from source, build, and package a release |

## Limitations

- Recognition is rule-based, so expect to correct some components; ambiguous boxes are flagged for review.
- OCR can misread handwriting, so check the text it fills in.
- A round letter with a wide gap after it can be read as a circle, and a circle drawn close to its label as a letter.
- Exported layouts use fixed positions and don't resize their contents with the window.

## License

MIT. See [LICENSE](LICENSE).
