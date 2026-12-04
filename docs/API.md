# Kenwood World – note di reverse engineering

Fonte: APK `com.kenwood.world` versione **k2.62.1.17380** (XAPK da APKPure),
analizzato estraendo le stringhe dai file DEX (`classes*.dex`) e associandole
alle classi che le usano. Nessuna chiamata reale è stata fatta ai server durante
l'analisi: i punti segnati come **da verificare** vanno confermati con
`scripts/probe.py`.

## Piattaforma

L'app è un "white label" della piattaforma **Drop Kitchen** di Adaptics
(pacchetti `com.adaptics.dropkitchen.*`), oggi parte del gruppo De'Longhi.
Gli stessi server servono anche altri marchi.

| Cosa | Valore |
|---|---|
| API REST | `https://api.getdrop.io/` (sovrascrivibile da preferenze/feature flag) |
| Bootstrap/TLS pinning | `https://bootstrap-android.kitchenos.com/` |
| Info paese (Gigya/CEP) | `https://drop-cep.delonghigroup.com/country-information/` → `middleware_hostname` |
| Tempo reale | MQTT su WebSocket (`/mqtt`) o MQTTS, client HiveMQ |

## Autenticazione (OAuth2, password grant)

```
POST https://api.getdrop.io/api/v1/organizations/2/auth/token
Content-Type: application/x-www-form-urlencoded

grant_type=password&username=<email>&password=<pwd>
&client_id=ad87ad75-c167-41b4-8e10-fda2a94c83d6
&client_secret=yKWg6EgJ8HXyQLNf0zn4f3jLx2toM3xO
```

Risposta (`TokenResponse`): `access_token`, `token_type`, `expires_in`,
`refresh_token`, `scope`, `user`.
Refresh: stesso endpoint con `grant_type=refresh_token&refresh_token=...`.
Revoca: `.../organizations/2/auth/revoke`.
Header: `Authorization: Bearer <access_token>`.

**Da verificare:** che i campi del form siano esattamente `client_id` /
`client_secret` nel corpo (nell'APK esistono come stringhe, probabilmente
annotazioni Retrofit `@Field`) e non in Basic Auth.

## Endpoint REST utili

| Metodo | Percorso | Note |
|---|---|---|
| GET | `api/v1/users/me/` | utente (`id`, `uri`, `email`, …) |
| GET | `{user_uri}/appliances` | `{"results": [UserAppliance]}` (**da verificare**) |
| GET | `{user_uri}/appliances/{applianceId}` | dettaglio |
| POST | `{user_uri}/appliances/{applianceId}/operate` | `{"command": ..., "value": ...}` |
| GET | `{user_uri}/events?type=<tipo>&client_id=<uuid>` | credenziali del canale eventi |
| GET | `api/v1/appliances/{id}` | profilo dal catalogo (es. 209) |

`UserAppliance`: `id`, `uri`, `alias`, `appliance`, `native_id`, `status`,
`created_at`, `socket_type`, `info[] {title, value}`.

`<tipo>` del canale (`EventsChannelType`): `ws`, `mqtt`, `mqtt-ws`, `mqtt5`,
`mqtt5-ws`, `none`.

## Canale eventi (MQTT)

Risposta di `/events` (`MqttEventsChannelDetails`):

```json
{
  "connection": {"host": "...", "port": 443, "username": "...", "password": "...",
                  "client_id": "...", "keep_alive": 60, "scheme": "WSS|MQTTS"},
  "events":  {"topic": "..."},
  "control": {"topic": "..."},
  "last_will": {"topic": "...", "message": "...", "delay": 0, "qos": 1}
}
```

Con `WSS` l'app si connette via WebSocket al percorso `/mqtt`. Ci si
iscrive al topic `events`. Ogni messaggio è un `SocketEventHolder`:

```json
{"appliance_id": 123, "step_id": null, "preset_id": null,
 "event": {"type": "...", "timestamp": ..., "value": ..., "description": ...}}
```

Tipi di evento (`SocketEvent$Type`): Temperature, TemperatureSetpoint,
TemperatureSetpointReached, ElapsedTime, RemainingTime, Duration, Weight,
LocalControlEnabled, DoorStatus, Program, ProgramAborted, ProgramPaused,
ProgramFinished, ProgramProgress, PreviousProgram, PreheatFinished, Heating,
TimeProgressing, Setting, Status, RemoteControlEnabled, AppliancePaired,
Progress, ActionRequiredMessage, ReleasingPressure, Power, Mode, Fan, Ion,
Brightness, ChildLock, FilterLife, FilterStatus, AQStatus, AQ, PM25.

Valori di `Status`: busy, error, local, off, on, paused, ready, running,
programmed, action_required, keep_warm, delay_start, operating, unknown.

Temperatura: `{"value": 80, "unit": "c"}`. Peso: `{"value": ..., "timestamp": ...}`.

**Da verificare:** la grafia esatta di `type` sul filo, l'unità dei tempi
(probabilmente secondi) e se `appliance_id` è l'id di `UserAppliance`.

## Comandi

- `operate` (`OperateCommandApplianceEvent`): Power, Mode, Fan, Ion,
  Brightness, ChildLock, Filter. Servono ai purificatori d'aria e non ai robot
  da cucina.
- Robot da cucina (`CommandApplianceEvent`): RemoteStart/Stop/Pause/Resume/
  Accept/Extend/Update/Reset, ScaleStart/Zero/Stop… L'app li invia legandoli a
  ricette o preset (`RemoteApplianceCommandProcessor.executeProgram`). Per
  sicurezza la macchina richiede comunque di girare la manopola per avviare
  ("dialToStart"). Questi comandi non sono ancora implementati.

## Modelli Kenwood connessi (catalogo Drop)

| id | Modello | Moduli |
|---|---|---|
| 168 | kCook Multi Smart | time, temperature, speed |
| 195 | CookEasy+ | time, temperature, speed, RemoteWeighing |
| 209 | Cooking Chef XL | time, temperature, speed, RemoteWeighing |

Gli altri profili (Chef, Chef XL, kMix, MultiOne, Titanium Patissier XL,
Prospero, SoupEasy, bilancia) servono solo per filtrare le ricette.

## Provisioning (non usato dall'integrazione)

Provisioning Wi-Fi ESP-IDF (protobuf `session`, `security0/1`, `wifi_config`)
tramite l'access point della macchina, `https://192.168.4.1/{networks,join,mac}`,
più messaggi personalizzati `GetPop` / `SetDeviceConfig` / `Shutdown`.
Il dispositivo non espone un'API locale documentata dopo l'abbinamento: lo stato
arriva solo dal cloud.
