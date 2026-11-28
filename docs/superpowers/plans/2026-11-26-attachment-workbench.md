# Attachment workbench

Use the supplied HTML as the default FastAPI workbench. Keep its report selection, split canvas, detection input and observability navigation. Connect the browser to the existing report, chat, evaluation and trace APIs. Preserve the previous workbench at a secondary route for its API debugging and evaluation review tools.

- Extend `tests/test_workbench.py` to verify the original canvas, report modal and trace drawer are served at `/`.
- Copy the supplied HTML into `app/workbench` and replace the sample state and responses with real API adapters.
- Run the backend and JavaScript tests and verify the rendered page in a browser.
