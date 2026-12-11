# Dr Anup Kumar Sharma

This research library turns research papers, theses, and working documents into readable web articles. It uses Python, Flask, Waitress, and SQLite, with HTML, CSS, and a small amount of JavaScript for the reader interface.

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

## Deploy for free on Render and Supabase

### Set up Supabase

1. Create a **Free** project on [Supabase](https://supabase.com/dashboard). Save the database password in your password manager. Under **Connect**, copy the **Session pooler** Postgres connection string (port 5432). Leave the password placeholder in that URL and provide the actual password separately in Render. [Supabase database connections](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. In **Storage**, create a private bucket named `research-documents`. Keep public access off. If you set a bucket upload limit, allow at least 25 MB. [Supabase Storage quickstart](https://supabase.com/docs/guides/storage/quickstart)
3. Under **Settings > API Keys**, create or copy a Supabase **secret key** (prefix `sb_secret_`). Keep both the secret key and the database connection string in Render's environment variables. [Supabase API keys](https://supabase.com/docs/guides/getting-started/api-keys)

### Configure Render

Use a **Free** Python Web Service with the GitHub repository and the `main` branch. Leave the disk section empty. Set the build command to `pip install -r requirements.txt`, the start command to `python app.py`, and the health check path to `/`. Configure these environment variables in the Render dashboard.

| Variable | Value |
| --- | --- |
| `FIELDNOTES_HOST` | `0.0.0.0` |
| `FIELDNOTES_HTTPS` | `1` |
| `FIELDNOTES_REQUIRE_CLOUD_STORAGE` | `1` |
| `FIELDNOTES_DATABASE_URL` | Supabase Session pooler connection string with its password placeholder |
| `FIELDNOTES_DATABASE_PASSWORD` | Supabase database password, exactly as saved |
| `FIELDNOTES_SUPABASE_URL` | Supabase project URL, such as `https://your-project.supabase.co` |
| `FIELDNOTES_SUPABASE_KEY` | Supabase server-side secret key |
| `FIELDNOTES_STORAGE_BUCKET` | `research-documents` (the default) |
| `FIELDNOTES_ADMIN_EMAIL` | Your admin email address |
| `FIELDNOTES_ADMIN_PASSWORD` | A strong password you choose |
| `FIELDNOTES_SECRET` | A separate stable random value. Use Render's **Generate** button. |
| `FIELDNOTES_SAMPLES` | `0` to start with an empty library |

The app uses Render's `PORT` automatically. On the first start it creates its tables in a private Postgres schema. Open `/admin` on your Render HTTPS URL to sign in and upload. Render Free can sleep after idle periods, and Supabase Free can pause inactive projects. [Render free hosting](https://render.com/docs/free) · [Supabase free limits](https://supabase.com/pricing)

### Paid Render with SQLite

To use a persistent disk with the local SQLite backend, choose a paid Render instance, mount a disk at `/var/data`, and set `FIELDNOTES_DATA=/var/data`. Leave the Supabase database and storage variables unset. [Render persistent disks](https://render.com/docs/disks)

## Library artwork

The built-in ImageGen tool generated `static/reading-room.png` with the following prompt.

> Website hero bitmap, landscape around 3:2. Sophisticated photoreal editorial still life for an academic research library, warm neutral monochrome with olive shadows. An open old book, low angled on a desk, with an oversized solid clear glass reading magnifier with a smooth black rim placed on the right-hand page. Behind it on the far right, two stacked black clothbound journals without readable text. Left of the composition simple softly shadowed taupe wall. Dramatic diagonal afternoon light on weathered ivory page edges. Crop slightly at the bottom, tactile fine photographic grain, deep chiaroscuro and quiet architectural composition. Palette tobacco, dark olive, olive-black, warm yellowed cream paper. Contemporary independent design publication photography, rich organic tones, clean simple silhouette. No readable text, no graphic overlay, no watermarks, no hands.
