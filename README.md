# World Networks

How has the world realigned since 1946? This app draws countries as a network
that changes year by year. The first layer is **UN General Assembly voting**:
countries that vote alike are linked, and blocs show up as clusters.

## Data

| Layer | Years | Source | Refresh |
|---|---|---|---|
| History | 1946 – latest release | Erik Voeten, *UN General Assembly Voting Data*, Harvard Dataverse (CC0) | Re-downloaded only when Dataverse publishes a new version |
| Live | years after that | Recorded plenary votes, UN Digital Library | Every run of the loader |

The live agreement scores use the same scoring rule as Voeten (same vote = 1,
one abstains = 0.5, opposite = 0), grouped by calendar year. Checked
against Voeten's 2024 numbers: correlation 0.989, average gap 0.018.

## How it is built

```
worldnet/
  config.py          settings from environment variables (DATA_DIR, DATABASE_URL)
  db.py              database tables (SQLite locally, PostgreSQL later)
  loader/
    history.py       Voeten data from Harvard Dataverse
    live.py          recent votes from the UN Digital Library
    refresh.py       runs both  ->  later an OpenShift CronJob
  web/
    main.py          FastAPI app: page + JSON API  ->  later a Deployment
    graph.py         builds the network and finds blocs (networkx, Louvain)
    static/          the page (HTML, CSS, D3.js)
```

Two separate programs share one database: the **loader** fills it, and the
**web app** only reads it. That split is what makes the container setup simple.

## Run it on your PC (Windows, PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m worldnet.loader.refresh       # first run: ~150 MB download
.\.venv\Scripts\python.exe -m uvicorn worldnet.web.main:app --port 8000
```

Then open http://localhost:8000. Run the refresh command again whenever you
want new votes.

## Run it in a container (Podman)

Build the image, which holds the code and packages but no data:

```powershell
podman build -t world-networks:0.2 .
```

**With the SQLite file** in `data/` (run the loader above once first):

```powershell
podman run --rm --name worldnet -p 8000:8000 -v "${PWD}\data:/data" world-networks:0.2
```

**With PostgreSQL** in a second container. First copy `db.env.example` to
`db.env` and set a password in it.

```powershell
podman network create worldnet-net
podman run -d --name worldnet-db --network worldnet-net --env-file db.env -v worldnet-db:/var/lib/postgresql/data docker.io/library/postgres:17
podman run --rm --network worldnet-net --env-file db.env -v "${PWD}\data:/data" world-networks:0.2 python -m worldnet.loader.refresh
podman run --rm --name worldnet --network worldnet-net --env-file db.env -p 8000:8000 world-networks:0.2
```

In order: a private network, the database, the loader (fills the database,
then ends), and the web app.

## API

- `GET /api/meta`: available years and data freshness
- `GET /api/network?year=1985&k=4`: nodes, links and blocs for one year
- `GET /api/country/IND`: agreement over time with major powers
- `GET /api/votes/latest?country=IND`: latest recorded UN votes
- `GET /healthz`: health check (for OpenShift)

## Roadmap

1. ~~Build the app locally~~
2. ~~Install Podman Desktop; run a ready-made container~~
3. ~~Containerfile: build and run this app as an image~~
4. PostgreSQL in a second container, volumes for data
5. Push the image to a registry (Quay.io)
6. Deploy on OpenShift (Developer Sandbox): Deployment, Service, Route, CronJob, Secret, storage
7. More layers: trade, migration, science collaboration, climate
