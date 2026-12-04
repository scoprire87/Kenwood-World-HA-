# Kenwood World per Home Assistant

Integrazione personalizzata (non ufficiale) che porta in Home Assistant lo stato
dei robot da cucina Kenwood connessi, usando lo stesso cloud dell'app
**Kenwood World**.

> ⚠️ Progetto sperimentale, ottenuto analizzando l'app Android. Non è affiliato
> né supportato da Kenwood o De'Longhi. Le API possono cambiare in qualsiasi momento.

## Elettrodomestici supportati

Solo i modelli con Wi-Fi che l'app abbina:

- Cooking Chef XL
- CookEasy+
- kCook Multi Smart

## Cosa fa

Gli aggiornamenti arrivano in tempo reale (push via MQTT, nessun polling).

| Entità | Tipo |
|---|---|
| Stato (pronto, in funzione, in pausa, …) | sensore |
| Temperatura e temperatura impostata | sensore |
| Tempo rimanente, trascorso, durata | sensore |
| Avanzamento (%) | sensore |
| Peso (bilancia remota) | sensore |
| Programma | sensore |
| In funzione, riscaldamento, controllo remoto | sensore binario |
| Ultimo evento (diagnostica, con il payload grezzo) | sensore |
| Connessione al cloud | sensore binario |

Il controllo remoto (avviare programmi) non c'è ancora: vedi [docs/API.md](docs/API.md).

## Installazione

### HACS (repository personalizzato)
1. HACS → menu ⋮ → *Repository personalizzati* → aggiungi l'URL di questo repo, categoria *Integrazione*.
2. Installa **Kenwood World** e riavvia Home Assistant.

### Manuale
Copia `custom_components/kenwood_world` nella cartella `config/custom_components/`
di Home Assistant e riavvia.

## Configurazione

*Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Kenwood World*.
Inserisci email e password dell'app. Le credenziali non vengono salvate: viene
conservato solo il refresh token.

## Prima prova: aiutaci a confermare il formato

Alcuni dettagli (nomi esatti degli eventi, unità dei tempi) non si leggono
dall'APK. Lo script di prova si collega con il tuo account e stampa ciò che
arriva, con i segreti mascherati:

```bash
pip install aiohttp paho-mqtt
python3 scripts/probe.py tua@email.it --listen 600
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
