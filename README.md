# easyjack-torznab

Indexer **Torznab** per usare [Easy Streams](https://easystreams.realbestia.com) (addon Stremio, "EasyJack") in **Prowlarr**, Sonarr e Radarr, con un comportamento il più possibile simile a Stremio: un episodio = un file, solo torrent che partono davvero.

Solo libreria standard di Python, nessuna dipendenza.

> Il progetto non ospita né indicizza contenuti: inoltra le richieste a un addon di terze parti. L'uso è sotto la tua responsabilità, nel rispetto delle leggi del tuo paese.

## Cosa fa

- **Più fonti:** Easy Streams e, opzionali, un'istanza di Torrentio (`TORRENTIO_URL`, per esempio TorrentioITA) e IlCorsaroViola (`ICV_URL`), interrogati insieme; i risultati sono uniti per info hash. Per i risultati che arrivano solo da Torrentio la bandiera 🇮🇹 non vale come audio italiano (conta anche i sottotitoli): vale solo il nome della release.
- **Ricerca** per testo (via Cinemeta → IMDb), `imdbid`, `tmdbid`; film, episodi e stagioni intere.
- **Un episodio = un file.** Nella ricerca di un episodio ogni torrent, anche un pack di stagione, è proposto come quell'episodio con la dimensione del solo file; il **trimmer** fa poi scaricare a qBittorrent solo quel file (come Stremio).
- **Stagione intera:** Easy Streams risponde per episodio, quindi vengono interrogati tutti gli episodi in parallelo (con cache). Un torrent che compare in più episodi è un pack, mostrato una volta con l'intervallo reale (`S01E07-E08`, non sempre `E01-E10`).
- **Solo torrent che partono:** seeders e peers reali chiesti ai tracker (scrape UDP BEP 15 e HTTP) — i tracker del torrent più una lista di tracker pubblici veloci, in parallelo, con un tempo massimo per ricerca. I torrent senza seed (o per cui nessun tracker risponde) vengono scartati, gli altri ordinati dal più seminato.
- **Partenza veloce:** ogni magnet contiene i tracker del torrent più i tracker pubblici veloci.
- **Controllo di velocità** (solo per i torrent presi da EasyJack): come farebbe una persona, un torrent che non riceve i metadati entro 5 minuti, o che dopo 10 minuti di prova va sotto 500 KB/s con più di 3 ore stimate, viene tolto dalla coda di Sonarr/Radarr con blocklist e cancellazione dei dati, e parte subito la ricerca di un'altra release. Mai oltre il 50%, mai se in coda o in pausa.
- **Trimmer** (solo per i torrent presi da EasyJack): quando Sonarr/Radarr aggiungono un torrent a qBittorrent, i file non richiesti vengono impostati su "Non scaricare". Per un pack di stagione si tengono solo gli episodi mancanti o migliori di quelli su disco; a import finito le voci rimaste nella coda di Sonarr vengono rimosse.
- **RSS simulato:** Easy Streams non ha un feed, quindi l'RSS si costruisce dagli elementi mancanti (e dagli upgrade sotto il cutoff dei custom format) di Sonarr/Radarr, con intervalli di cortesia.
- Titoli normalizzati per Sonarr/Radarr (nome ufficiale, anno, tag `ITA` dalla bandiera nella descrizione), categorie SD/HD/UHD/anime.
- Stato persistente in `data/state.json`; pagina di stato `/status`; healthcheck Docker.

## Avvio (Docker)

```bash
cp .env.example .env     # API_KEY, chiavi di Sonarr/Radarr
docker compose up -d
curl http://localhost:8001/health      # -> ok
```

Consigliato in qBittorrent: *Opzioni → Download → "Mantieni i file non selezionati nella cartella .unwanted"*, così i pezzi dei file saltati non finiscono accanto agli episodi da importare.

## Configurazione in Prowlarr

`Indexers → Add Indexer → Generic Torznab`:

| Campo | Valore |
|---|---|
| URL | `http://<host>:8001` (se Prowlarr è in Docker: `http://host.docker.internal:8001`) |
| API Key | il valore di `API_KEY` |
| Categorie | `2000,5000,5070` |

## Variabili d'ambiente

| Variabile | Default | Significato |
|---|---|---|
| `API_KEY` | | chiave richiesta da `/api` e `/status` |
| `PORT` | `8001` | porta HTTP |
| `ES_BASE` / `ES_CONFIG` | Easy Streams pubblico | indirizzo e configurazione dell'addon |
| `TORRENTIO_URL` / `TORRENTIO_MAX_PER_MIN` | / `30` | fonte Torrentio: indirizzo dell'addon con la sua configurazione (la parte prima di `/manifest.json`) e massimo di richieste al minuto |
| `ICV_URL` | | seconda fonte: indirizzo dell'addon IlCorsaroViola con la sua configurazione (la parte prima di `/manifest.json`); i risultati vengono uniti a quelli di Easy Streams |
| `ICV_MAX_PER_MIN` / `ICV_IN_SEASON` / `ICV_IN_RSS` | `5` / `2` / `0` | IlCorsaroViola blocca l'IP per minuti oltre ~8 richieste al minuto (IP condiviso con Stremio): budget rigido, poi la fonte viene saltata; dopo un 429 si rispetta `Retry-After` |
| `CACHE_TTL` / `EMPTY_TTL` / `META_TTL` | `1800` / `300` / `86400` | cache (s) di risultati, risultati vuoti, titoli Cinemeta |
| `MIN_INTERVAL` | `0.7` | secondi minimi tra due richieste all'upstream |
| `ALLOW_PACKS` | `1` | pack nelle ricerche di stagione |
| `SEASON_SEARCH` / `SEASON_WORKERS` / `SEASON_MAX_EPS` | `1` / `4` / `40` | ricerca stagione intera |
| `MIN_SEEDERS` | `1` | sotto questa soglia il torrent non viene restituito |
| `UNKNOWN_SEEDERS` | `drop` | `drop` scarta i torrent per cui nessun tracker risponde, `keep` li tiene (con `UNKNOWN_AS` seeders) |
| `SCRAPE` | `1` | chiede seeders/peers ai tracker |
| `SCRAPE_OWN_TRACKERS` | `1` | interroga anche i tracker propri di ogni torrent |
| `SCRAPE_BUDGET` / `SCRAPE_TIMEOUT` / `SCRAPE_TTL` | `5` / `3` / `1800` | tempo massimo per ricerca, per tracker, cache (s) |
| `FAST_TRACKERS` | opentrackr, stealth.si, ... | tracker pubblici (virgola) usati per lo scrape e aggiunti ai magnet |
| `MAX_MAGNET_TRACKERS` | `30` | tracker al massimo in un magnet |
| `SONARR_URL` / `SONARR_KEY` / `RADARR_URL` / `RADARR_KEY` | | per RSS simulato e trimmer |
| `RSS_SIMULATE`, `RSS_MAX_FETCH`, `RSS_*_TTL`, `RSS_UPGRADES` | | RSS simulato |
| `TRIMMER` | `1` | attiva il trimmer (con `0` i pack negli episodi sono etichettati come stagione) |
| `QBIT_URL` / `QBIT_USER` / `QBIT_PASS` | `http://host.docker.internal:8081` | WebUI qBittorrent (utente/password non servono con il bypass per la rete locale) |
| `SONARR_CATEGORY` / `RADARR_CATEGORY` | `sonarr` / `radarr` | categorie qBittorrent di Sonarr/Radarr |
| `INDEXER_MATCH` | `easyjack` | il trimmer tocca solo i download presi da un indexer con questo nome |
| `TRIM_INTERVAL` / `TRIM_MAX_PROGRESS` | `10` / `0.5` | ogni quanti secondi controlla; oltre questa percentuale non tocca il torrent |
| `TRIM_CLEANUP` | `1` | rimuove dalla coda di Sonarr le voci rimaste dei pack importati |
| `TRIM_DRY_RUN` | `0` | `1` = scrive nei log cosa farebbe senza modificare nulla |
| `SPEED_CHECK` | `1` | attiva il controllo di velocità |
| `SPEED_META_MIN` / `SPEED_GRACE_MIN` | `5` / `10` | minuti concessi per i metadati / durata della prova di velocità |
| `SPEED_MIN_KBS` / `SPEED_MAX_ETA_H` | `500` / `3` | scartato se sotto questa velocità media **e** con più di queste ore stimate |
| `SPEED_MAX_PROGRESS` | `0.5` | mai scartato oltre questa frazione scaricata |

## Endpoint

| Percorso | |
|---|---|
| `/api?t=caps` | capacità Torznab |
| `/api?t=search\|tvsearch\|movie&...&apikey=` | ricerca |
| `/health` | `ok` |
| `/status?apikey=` | pagina con ultime ricerche (trovati/restituiti/scartati e perché) e decisioni del trimmer; `/status.json` in JSON |

## Struttura

```
app/main.py              avvio: server, salvataggio stato, trimmer
app/easyjack/config.py   variabili d'ambiente
app/easyjack/upstream.py Easy Streams e Cinemeta (cache, rate limit)
app/easyjack/releases.py stream -> release (titolo, dimensione, magnet, mappa file)
app/easyjack/health.py   scrape dei tracker, filtro e ordinamento
app/easyjack/search.py   ricerche Torznab (episodio, stagione, film, testo)
app/easyjack/rss.py      RSS simulato da Sonarr/Radarr
app/easyjack/trimmer.py  selezione dei file in qBittorrent
app/easyjack/speedcheck.py  controllo di velocità (scarta e fa cercare un'altra release)
app/easyjack/server.py   HTTP: /api, /health, /status
tests/                   test (python -m unittest discover -s tests -t .)
```

## Licenza

MIT
