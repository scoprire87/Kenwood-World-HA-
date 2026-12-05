# Kenwood World & Kenwood Me per Home Assistant

Integrazione personalizzata (non ufficiale) che porta in Home Assistant lo stato
dei robot da cucina Kenwood connessi. Supporta entrambe le app Kenwood:

- **Kenwood World**, la piattaforma storica (cloud Drop Kitchen, eventi MQTT);
- **Kenwood Me**, la nuova app (cloud KitchenOS, eventi WebSocket).

> ⚠️ Progetto sperimentale, ottenuto analizzando l'app Android. Non è affiliato
> né supportato da Kenwood o De'Longhi. Le API possono cambiare in qualsiasi momento.

## Elettrodomestici supportati

| App | Modelli connessi |
|---|---|
| Kenwood World | Cooking Chef XL, kCook Multi Smart, CookEasy+ |
| Kenwood Me | modelli di nuova generazione abbinati nell'app (es. Cooking Chef "Halo") |

A dicembre 2026 Cooking Chef XL e kCook Multi Smart **non** sono nel catalogo di
Kenwood Me: per questi usa l'account Kenwood World. Se hai elettrodomestici su
entrambe le app, aggiungi l'integrazione due volte, una per app.

## Cosa fa

Gli aggiornamenti arrivano in tempo reale (push via WebSocket, nessun polling).
Verificato con un kCook Multi Smart: stato, temperatura, temperatura impostata,
velocità e tempo trascorso (senza timer il kCook conta in avanti).

| Entità | Tipo |
|---|---|
| Stato (pronto, in funzione, in pausa, …) | sensore |
| Temperatura e temperatura impostata | sensore |
| Tempo rimanente, trascorso, durata | sensore |
| Avanzamento (%) | sensore |
| Peso (bilancia remota) | sensore |
| Programma, fase, velocità, messaggi della macchina | sensore |
| Codice errore (con il messaggio della macchina) | sensore |
| In funzione, riscaldamento, controllo remoto, problema | sensore binario |
| Ultimo evento (diagnostica, con il payload grezzo) | sensore |
| Connessione al cloud | sensore binario |

Il controllo remoto (avviare programmi) non c'è ancora: vedi [docs/API.md](docs/API.md).

## Installazione

### HACS (repository personalizzato)
Il repository deve essere **pubblico** (HACS non legge i repository privati).

1. HACS → menu ⋮ in alto a destra → *Repository personalizzati*.
2. Repository: `https://github.com/scoprire87/Kenwood-World-HA-`, tipo *Integrazione* → *Aggiungi*.
3. Cerca **Kenwood World & Kenwood Me** in HACS → *Scarica* (scegli l'ultima release).
4. Riavvia Home Assistant.

### Manuale
Copia `custom_components/kenwood_world` nella cartella `config/custom_components/`
di Home Assistant e riavvia.

## Configurazione

*Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Kenwood World*.
Scegli l'app (Kenwood World o Kenwood Me) e inserisci email e password.
I login social (Google/Apple) di Kenwood Me non sono supportati. Le credenziali non vengono salvate: viene
conservato solo il refresh token.

## Prima prova: aiutaci a confermare il formato

Alcuni dettagli (nomi esatti degli eventi, unità dei tempi) non si leggono
dall'APK. Lo script di prova si collega con il tuo account e stampa ciò che
arriva, con i segreti mascherati:

```bash
pip install aiohttp paho-mqtt
python3 scripts/probe.py tua@email.it --listen 600            # Kenwood World
python3 scripts/probe.py tua@email.it --app me --listen 600   # Kenwood Me
```

Mentre ascolta, usa il robot (avvia un programma, cambia la temperatura) e
apri una issue con l'output.

Per i log dettagliati in Home Assistant:

```yaml
logger:
  logs:
    custom_components.kenwood_world: debug
```

## Sviluppo

```bash
pip install pytest-homeassistant-custom-component paho-mqtt
pytest
```
