# easyjack-torznab

Ponte **Torznab** per usare [Easy Streams](https://easystreams.realbestia.com) (addon Stremio, "EasyJack") come indexer in **Prowlarr**, Sonarr e Radarr.

Traduce le ricerche Torznab in richieste `stream` dell'addon Stremio e restituisce i torrent trovati (infoHash + tracker) come item Torznab con link magnet. Usa solo la libreria standard di Python, nessuna dipendenza.

> Prototipo. Il progetto non ospita ne' indicizza contenuti: inoltra le richieste a un addon di terze parti. L'uso e' sotto la tua responsabilita', nel rispetto delle leggi del tuo paese.

## Funzioni

- Ricerca per testo (via Cinemeta → IMDb), `imdbid` e `tmdbid`; film e serie (`season`/`ep`)
- Categorie Torznab (film/serie, SD/HD/UHD, anime) ricavate dal titolo
- Normalizzazione dei titoli perche' Sonarr/Radarr li riconoscano (nome ufficiale, anno, tag `ITA`)
- Pack di stagione opzionali (`ALLOW_PACKS=1`), presentati come `S01E01-EnN`
- **Ricerca per stagione intera** (es. ricerca interattiva di una stagione in Sonarr): Easy Streams risponde solo per singolo episodio, quindi vengono interrogati tutti gli episodi della stagione in parallelo (con cache) e i risultati uniti; un torrent che compare in piu' episodi e' un pack e viene mostrato una sola volta. La prima ricerca di una stagione richiede qualche decina di secondi, le successive usano la cache
- **RSS simulato**: Easy Streams non ha un feed, quindi l'RSS viene costruito interrogando gli elementi mancanti (e gli upgrade sotto il cutoff dei custom format) di Sonarr/Radarr, con cache e intervalli di cortesia verso il server remoto
- Cache delle risposte, rate limit verso l'upstream, API key opzionale

## Avvio (Docker)

```bash
cp .env.example .env     # poi modifica API_KEY ed eventuali chiavi Sonarr/Radarr
docker compose up -d
curl http://localhost:8001/health      # -> ok
```

Il compose monta `./app` in sola lettura e `./data` per lo stato (`state.json`, con la data di prima comparsa di ogni release).

## Configurazione in Prowlarr

`Indexers → Add Indexer → Generic Torznab`:

| Campo | Valore |
|---|---|
| URL | `http://<host>:8001` (se Prowlarr e' in Docker: `http://host.docker.internal:8001`) |
| API Key | il valore di `API_KEY` |
| Categorie | `2000,5000,5070` |

Poi sincronizza con Sonarr/Radarr come per qualsiasi altro indexer.

## Variabili d'ambiente

| Variabile | Default | Descrizione |
|---|---|---|
| `API_KEY` | vuota | chiave richiesta nelle chiamate (vuota = disattivata) |
| `PORT` | `8001` | porta di ascolto |
| `ES_BASE` / `ES_CONFIG` | Easy Streams / vuota | addon Stremio a monte e relativa configurazione |
| `ALLOW_PACKS` | `0` | accetta i pack di stagione |
| `FAKE_SEEDERS` | `5` | seeders riportati quando nessun tracker risponde allo scrape |
| `SCRAPE` | `1` | chiede seeders/peers reali ai tracker UDP pubblici (scrape BEP 15), cache per torrent |
| `SCRAPE_TRACKERS` | opentrackr, stealth.si, torrent.eu.org, demonii, desync, qu.ax | tracker UDP interrogati (separati da virgola); vale il valore piu alto |
| `SCRAPE_TIMEOUT` | `3` | secondi di attesa per tracker |
| `SCRAPE_TTL` | `1800` | secondi di cache dei conteggi |
| `EMPTY_SAMPLE` | `1` | query vuota: `1` titolo di esempio, `0` nessun risultato |
| `CACHE_TTL` / `EMPTY_TTL` | `1800` / `300` | durata cache (s) per risultati / risultati vuoti |
| `MIN_INTERVAL` | `0.7` | secondi minimi tra due chiamate all'upstream |
| `RSS_SIMULATE` | `1` | attiva l'RSS simulato |
| `SONARR_URL`, `SONARR_KEY`, `RADARR_URL`, `RADARR_KEY` | vuote | necessari per l'RSS simulato |
| `RSS_MAX_FETCH` | `6` | interrogazioni upstream per ogni chiamata RSS |
| `RSS_RECENT_TTL` / `RSS_OLD_TTL` | `1800` / `21600` | ricontrollo elementi recenti (<7 giorni) / vecchi |
| `RSS_UPGRADES` | `1` | propone release anche per elementi gia' presenti sotto il cutoff |
| `RSS_UPGRADE_RECENT_TTL` / `RSS_UPGRADE_OLD_TTL` | `3600` / `86400` | ricontrollo degli upgrade |
| `SEASON_SEARCH` | `1` | ricerca per stagione intera (interroga ogni episodio) |
| `SEASON_WORKERS` | `4` | richieste in parallelo verso l'upstream per una ricerca di stagione |
| `SEASON_MAX_EPS` | `40` | episodi interrogati al massimo per stagione |
| `SAMPLE_ID` / `SAMPLE_SERIES_ID` | `tt0133093` / `tt0944947` | titoli di esempio per le query vuote |
| `STATE_FILE` | `/data/state.json` | file di stato |

## Endpoint

- `GET /health` → `ok`
- `GET /api?t=caps` → capabilities Torznab
- `GET /api?t=search|tvsearch|movie&q=...&apikey=...`

## Licenza

[MIT](LICENSE)
