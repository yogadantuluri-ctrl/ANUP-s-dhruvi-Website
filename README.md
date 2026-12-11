# ANUP-s-dhruvi-Website

Fieldnotes is a self-hosted library that turns research papers, theses, and working documents into readable web articles. It uses Python, Flask, Waitress, and SQLite, with HTML, CSS, and a small amount of JavaScript for the reader interface.

## Run locally

Use Python 3.11 or later. In PowerShell, open the project directory and run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open [the library](http://127.0.0.1:8000). The local admin email defaults to `admin@fieldnotes.local` and the server prints a temporary password at startup. To use your own credentials, set `FIELDNOTES_ADMIN_EMAIL` and `FIELDNOTES_ADMIN_PASSWORD` before starting it. The server listens on the loopback address by default.

## Publish a document

1. Open [Admin workspace](http://127.0.0.1:8000/admin) and sign in.
2. Choose a PDF with selectable text, DOCX, Markdown, or UTF-8 or UTF-16 text file up to 25 MB. PDFs can contain up to 350 pages.
3. Review the draft. Edit the title, author, document type, topic, description, or body as needed. On a new line, use `##` for a section, `###` for a subsection, and `-` for a bullet. Use blank lines between paragraphs.
4. Choose **Save and preview** to check the article and its generated table of contents. Return to editing and choose **Publish article** when it is ready. Published articles appear immediately in the library. **Return to draft** removes public access.
5. To permanently remove a draft, published article, or sample, choose **Delete** next to it in the admin workspace and confirm. This also removes the stored original and bookmarks for that article.

The web article preserves text, lists, and PDF tables with recognizable grid lines. Readers can download the original for figures and original page layout. Run OCR before importing image-only scans. Review the reading order, tables, headings, and any characters marked � when the PDF uses a complex layout or custom fonts.

## Reader accounts and storage

Everyone can open published articles. A reader account stores a private reading list. The SQLite database in `data/library.sqlite3` stores drafts, published articles, original documents, and reader accounts. Set `FIELDNOTES_DATA` to use a different storage directory. The default library contains three labeled sample articles. Set `FIELDNOTES_SAMPLES=0` before the first run with a new database to start with an empty collection.

## Deploy on Render

Store the source in a private GitHub repository. Keep `data/` and credentials out of Git so local documents, drafts, and reader accounts stay private.

1. Create a paid Python Web Service on Render and connect it to your repository. Set the build command to `pip install -r requirements.txt` and the start command to `python app.py`. [Render Flask deployment guide](https://render.com/docs/deploy-flask)
2. Attach a persistent disk mounted at `/var/data`. Render keeps files stored there across deploys and restarts. [Render persistent disk documentation](https://render.com/docs/disks)
3. Set these environment variables in the Render dashboard.

| Variable | Value |
| --- | --- |
| `FIELDNOTES_HOST` | `0.0.0.0` |
| `FIELDNOTES_DATA` | `/var/data` |
| `FIELDNOTES_HTTPS` | `1` |
| `FIELDNOTES_ADMIN_EMAIL` | Your admin email address |
| `FIELDNOTES_ADMIN_PASSWORD` | A strong password you choose |
| `FIELDNOTES_SECRET` | A separate stable random value. Generate one with `python -c "import secrets; print(secrets.token_hex(32))"`. |
| `FIELDNOTES_SAMPLES` | `0` to start with an empty library |

Fieldnotes uses Render’s `PORT` automatically. After deployment, open `/admin` on the service’s HTTPS URL. The hosted database starts separately from the local one. To carry over existing articles and accounts, transfer a SQLite backup to the persistent disk privately.

### Vercel

Vercel supports Flask, but a Vercel setup for this library requires a hosted database and object storage for documents. Upload large PDFs directly to object storage so they bypass the function request limit. The current version stores its data in a local SQLite file. [Flask on Vercel](https://vercel.com/docs/frameworks/backend/flask) · [Vercel Function upload limits](https://vercel.com/docs/errors/function_payload_too_large)

## Library artwork

The built-in ImageGen tool generated `static/reading-room.png` with the following prompt.

> Website hero bitmap, landscape around 3:2. Sophisticated photoreal editorial still life for an academic research library, warm neutral monochrome with olive shadows. An open old book, low angled on a desk, with an oversized solid clear glass reading magnifier with a smooth black rim placed on the right-hand page. Behind it on the far right, two stacked black clothbound journals without readable text. Left of the composition simple softly shadowed taupe wall. Dramatic diagonal afternoon light on weathered ivory page edges. Crop slightly at the bottom, tactile fine photographic grain, deep chiaroscuro and quiet architectural composition. Palette tobacco, dark olive, olive-black, warm yellowed cream paper. Contemporary independent design publication photography, rich organic tones, clean simple silhouette. No readable text, no graphic overlay, no watermarks, no hands.
