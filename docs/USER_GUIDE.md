# PostStudio user guide

Start with the [installation and first test run](../README.md) to set up PostStudio.

## Import a request

Open **Paste request**, paste the request, and choose **Analyze**. Review the method, target URL, and detected fields. Save the request to the library if you want to reuse it.

| Format | What to paste |
| --- | --- |
| Tool configuration | JSON containing `request` and an optional `parameters` schema. The [Echo Demo](../example_post.json) shows the full structure. |
| Tool schema | JSON with `input_schema` or an OpenAI `function` object. Add the target URL and body after importing. |
| cURL | A cURL command, such as one copied from your browser's developer tools. |
| Raw HTTP request | The request line and headers, then a blank line and an optional body. |
| JSON body | A JSON object or array. Set the URL and method under **Target**. |

## Edit templates and save test cases

Select **Edit template** to open the editor. Put each header on its own line in the form `Name: Value`. Put `{{message}}` inside a JSON string to make PostStudio generate an input field for it. Placeholders also work in URLs and headers. Schema fields with `enum` become dropdowns, and fields listed in `required` become required inputs. You can also fill empty JSON strings from the form.

Choose **Apply for this session** to use an edit temporarily, or **Save** to update the library. **Request** shows the rendered preview. The checklist identifies missing or invalid values. The **Analysis** tab offers findings and suggested changes.

Choose **Save test case** to name a set of inputs. Click the saved test case under its request in the library to load it. Saving it with the same name updates it. A new name creates another test case.

## Read responses and timings

After sending a request, PostStudio opens **Response** with the HTTP status, headers, body, and timings. Under **History**, select a run to view the sent body and the recorded response. **Load values from this run** restores the saved form values.

| Timing | What it measures |
| --- | --- |
| DNS, TCP, TLS | Name resolution, connection setup, and the TLS handshake when applicable, measured on a separate connection. |
| TTFB | Time from starting the HTTP request until the response headers arrive. |
| Total | Time from starting the HTTP request until the response body has been read. |

History shows the median and p95 when several runs are available. Compare the separate connection measurements independently of the HTTP total.

## Browser mode

1. Click **Browser mode** and start Edge or Chrome. PostStudio launches it with a separate browser profile.
2. Open your test site. With the local echo server from the [first test run](../README.md#first-test-run), you can open `http://127.0.0.1:8765/`.
3. Select a row to inspect the URL, method, headers, and available response data.
4. Enable **Pause** to review matching requests before they are sent. Use the URL filter to narrow the match.
5. Choose **Forward unchanged**, **Forward edited**, or **Block**. Choose **Save as request** to add the selected request to the library.

PostStudio replaces some recognized credentials with placeholders when capturing a request. Review the URL, headers, and body for private data before sharing a template.
