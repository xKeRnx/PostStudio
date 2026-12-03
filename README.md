# PostStudio by KeRnWS

![PostStudio by KeRnWS – Test and replay HTTP requests](docs/images/poststudio-banner.png)

**PostStudio is a Windows desktop app for testing and replaying HTTP requests.** Paste a request, fill in the detected fields, and check the URL, headers, and body before sending. The local library keeps responses and timings available for review.

[Installation](#installation) · [First test run](#first-test-run) · [User guide](docs/USER_GUIDE.md) · [Build the Windows executable](#build-the-windows-executable)

![PostStudio showing the Echo Demo, input fields, and request preview](docs/images/request.png)

## Installation

You'll need Windows and Python 3.10 or later with Tkinter. Browser mode also requires Microsoft Edge or Google Chrome.

Run these commands in PowerShell.

```powershell
git clone https://github.com/xKeRnx/PostStudio.git
cd PostStudio
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run.bat
```

Replace `3.12` with your installed Python version if needed. If you prefer a ZIP download, select **Code → Download ZIP**, extract the archive, and run the last three commands from the extracted folder.

## First test run

1. Select **Echo Demo** in the library. PostStudio loads the bundled [example template](example_post.json) on first launch.
2. Under **Fields**, enter `Hello, PostStudio!` in `message`. The `demo` mode is preselected. You can leave `details.label` blank.
3. Click **Check** and review the generated JSON under **Request**.
4. Click **Send** and confirm the destination. The example uses the public echo service `httpbin.org`. Use sample values for this request.
5. Open **Response** to see the HTTP status, headers, body, and timings. You can find the saved run under **History**.

To run the example entirely on your machine, start `py examples/echo_server.py` in a second terminal and set the target URL to `http://127.0.0.1:8765/echo`. The local server echoes the JSON body as shown below.

![Successful local test showing HTTP 200, timings, and the JSON response](docs/images/response.png)

## Features

| Area | What you can do |
| --- | --- |
| Import | Paste tool configurations, tool schemas, cURL commands, raw HTTP requests, and JSON bodies. |
| Fields | Fill in placeholders, schema parameters, and empty JSON fields. See which required fields are missing or invalid. |
| Templates | Edit the URL, method, headers, and body, then preview the rendered request. |
| Test cases | Save named sets of values and load them back into the form. |
| Response and history | Review statuses, bodies, and timings, compare previous runs, or send a request again. |
| Browser mode | Inspect requests from your test site in a separate Edge or Chrome profile, pause and edit them, or save them as templates. |
| Analysis | Check templates for issues such as missing headers, unused schema fields, and JSON escaping. |

The [user guide](docs/USER_GUIDE.md) covers import formats, template editing, browser mode, and how to read the timing measurements.

## Local data

PostStudio creates `post_studio.db` beside the application. This SQLite database stores templates, test cases, and run data, including URLs and request and response bodies. Keep the database, your own templates, and traffic captures local if they contain private data.

PostStudio omits recognized secret fields from saved value sets. **Remember credentials** encrypts those field values through Windows DPAPI. Templates and run data may contain plaintext.

## Build the Windows executable

After setting up the project, install PyInstaller and run the build script.

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\build_exe.bat
```

Open `dist\PostStudio.exe` on Windows. The executable contains its Python runtime. Put it in a writable folder so PostStudio can create its local library.

Run the offline self-test to check imports, template rendering, and the library.

```powershell
.\.venv\Scripts\python.exe studio_selftest.py
```

## License

Copyright © 2026 KeRnWS. Released under the [Apache License 2.0](LICENSE). See the [changelog](CHANGELOG.md) for version history.
