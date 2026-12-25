# India Movie Tracker (Cloud Sync for CleanYourTV)

Automatically fetches daily Indian movie releases (**Bollywood, South Indian, Hollywood & regional cinema**) from the **TMDB API (`region=IN`)**, detects postponements/date changes using persistent history, tracks OTT platforms, and publishes one lightweight JSON file (`data/india_movies_live.json`) for your Android/Google TV.

Your PC does **not** need to stay ON.

## Setup (One-Time)

1. Create a new **Public** GitHub repository (e.g. `india-movie-tracker`) and upload these files.
2. Go to **Settings -> Actions -> General -> Workflow permissions** and enable **Read and write permissions**.
3. Go to **Settings -> Secrets and variables -> Actions -> New repository secret**:
   - Name: `TMDB_API_KEY`
   - Value: your free TMDB **API Key (v3)** or **Read Access Token (v4)** from https://www.themoviedb.org/settings/api
4. Open the **Actions** tab -> **Daily India Movie Sync** -> **Run workflow** once to generate `data/india_movies_live.json`.
5. Your TV feed URL will be:
   ```
   https://raw.githubusercontent.com/<YOUR_USERNAME>/<YOUR_REPO>/main/data/india_movies_live.json
   ```

## Security
- `TMDB_API_KEY` is stored **only** in GitHub Secrets and never written to source code, logs, or JSON output.
- Generated JSON contains only public movie metadata and TMDB poster paths.
