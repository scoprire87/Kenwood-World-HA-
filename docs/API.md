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
| GET | `api/v1/users/me` | utente (`id`, `uri`, …). ✅ verificato; **con la `/` finale risponde 404** |
| GET | `{user_uri}/appliances` | `{"query", "results": [UserAppliance], "meta": {page, per_page, num_results, total}}` ✅ verificato |
| GET | `{user_uri}/appliances/{applianceId}` | dettaglio |
| POST | `{user_uri}/appliances/{applianceId}/operate` | `{"command": ..., "value": ...}` |
| GET | `{user_uri}/events?type=<tipo>&client_id=<uuid>` | credenziali del canale eventi |
| GET | `api/v1/appliances/{id}` | profilo dal catalogo (es. 209) |

`UserAppliance`: `id`, `uri`, `alias`, `appliance`, `native_id`, `status`,
`created_at`, `socket_type`, `info[] {title, value}`.

`<tipo>` del canale: il server accetta solo **`ws`, `mqtt`, `mqtt5`**
(risposta 400: "Invalid type, it should be either ws, mqtt or mqtt5").

`UserAppliance` reale (verificato, valori anonimizzati):

```json
{"id": "01923d40-…", "uri": "/api/v1/users/<uid>/appliances/01923d40-…",
 "created_at": 1727604463, "native_id": "98CDAC……", "claim_type": "P",
 "alias": null, "socket_type": "ws",
 "appliance": {"id": 209, "name": "Cooking Chef XL", "category": "Standmixer",
               "type": "smart", "analytics_id": "cooking-chef-xl-209", …}}
```

`socket_type` (`ws` | `mqtt` | `none`/null) decide quale canale usa l'app
(`EventsSocketControllerInput.requiredSocketType`). Cooking Chef XL e kCook
Multi hanno `ws`. La bilancia (id 172) ha `type: "local"` e `socket_type: null`:
è solo Bluetooth.

Il login restituisce già l'utente completo in `user` (`id`, `uri`, `email`,
`locale`, `organization {id: 2, name: "Kenwood"}`, …), e `expires_in` vale 86400.

## Canale eventi WebSocket (`type=ws`)

`WebEventsChannelDetails {events_url}`: l'app apre un WebSocket semplice
(OkHttp) verso `events_url`. È il canale usato dai robot con `socket_type: "ws"`.
**Da verificare:** il formato di `events_url` e dei messaggi.

## Canale eventi MQTT (`type=mqtt` / `mqtt5`)

Risposta reale (verificata):

```json
{
  "connection": {"host": "mqtt.getdrop.io", "port": 443, "scheme": "wss",
                  "username": "user-<uid>", "password": "…",
                  "client_id": "<uid>-<uuid>", "keep_alive": 60},
  "control": [{"topic": "drop/users/<uid>/cmds"}],
  "events":  [{"topic": "drop/users/<uid>/clients/<uid>-<uuid>/events"}],
  "last_will": {"delay": 10, "qos": 2, "topic": "drop/subscriptions/client-died",
                "message": "{\"client_id\":\"<uid>-<uuid>\",\"user_id\":<uid>}"}
}
```

Nota: `events` e `control` sono **liste** di oggetti `{topic}`.

⚠️ **Al 2026-12-04 il broker `mqtt.getdrop.io` non esiste più nel DNS**
(NXDOMAIN da DNS pubblico), anche se l'API continua a restituirlo. Il canale
MQTT è quindi inutilizzabile; resta il canale WebSocket (`type=ws`).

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

Errori: `ActionRequiredMessage` (e `ApplianceExecutionError`) hanno valore
`{"message": "testo già tradotto dal server", "code": ...}` (`ActionRequiredMessageValue`);
lo stato passa a `action_required` o `error`. Formato del codice non ancora visto dal vivo.

Temperatura: `{"value": 80, "unit": "c"}`. Peso: `{"value": ..., "timestamp": ...}`.

### Canale WebSocket (verificato 2026-12-04)

`GET {user_uri}/events?type=ws&client_id=<uuid>` → `{"events_url": "wss://events.getdrop.io/ws/user/<JWT>"}`.
Il JWT è **nel percorso** (va trattato come un segreto). È un WebSocket
semplice: ogni messaggio testo è un evento.

```json
{"user_id": 1, "appliance_id": "<UUID della UserAppliance>", "native_id": "<MAC>",
 "step_id": null, "preset_id": null,
 "event": {"type": "RemainingTime", "value": 539, "timestamp": 1764850000}}
```

- `type` è in CamelCase (`Status`, `Temperature`, `TemperatureSetpoint`,
  `Setting`, `RemainingTime`...); `appliance_id` è l'`id` (UUID) di
  `UserAppliance`.
- Alla connessione il server rimanda gli ultimi stati noti.
- Tempi in secondi. Senza timer impostato `RemainingTime` **conta in avanti**
  (tempo trascorso, +1 al secondo); l'integrazione lo riconosce e lo mostra
  come tempo trascorso.
- `Setting` sul kCook Multi Smart è la **velocità**: 482 = velocità 1,
  483 = velocità 2, … (visti 482–493 cambiando velocità). Il Cooking Chef XL
  non è ancora verificato. `GET api/v1/appliances/{id}` restituisce solo
  nome, categoria e immagini: nessuna tabella delle impostazioni.
- `TemperatureSetpoint` sul kCook: la minima impostabile è 30 °C; 29 vuol
  dire riscaldamento spento (0 sul display). L'integrazione mostra 0 e
  "Riscaldamento" spento.
- Il kCook aggiorna il cloud quando lavora: le modifiche fatte a robot fermo
  arrivano alla partenza successiva.
- Osservato il 2026-12-26: con il kCook in uso i dati non arrivavano finché
  non si apriva l'app. L'app chiama `{user_appliance_uri}/subscribe` quando
  apre la schermata di un elettrodomestico e `{user_appliance_uri}/unsubscribe`
  quando la chiude (`ApplianceEventsSubscriptionUseCase`). L'integrazione fa
  `POST .../subscribe` alla connessione e ogni 5 minuti (metodo e durata della
  sottoscrizione da verificare; se il server risponde 405 riprova con PUT).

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

---

# Kenwood Me (app `com.kenwood.kos`)

Fonte: APK **k3.83.2.35239** (XAPK da APKPure). Kenwood Me è la nuova app
Kenwood, costruita sulla piattaforma **KitchenOS** di Adaptics (nome in codice
"Fresco"), con account AWS Cognito.

## Modelli

Kenwood Me **non ha un elenco fisso nell'APK**: scarica il catalogo da
`https://configs.fresco-kitchenos.com/v1/{locale}/kenwood/appliance_categories.json`.
Il catalogo `it-IT` (consultato il 2026-12-04) contiene: Halo, Cooking Chef
Sally's Edition, Kenwood Go, Chef, Chef XL, Baker, Baker XL, kMix, Titanium
Chef Baker (KVC85/KVL85), Chef XL Pro, MultiTasker, MultiPro Go, MultiPro Go
Blend, MyPizzeria.

**Cooking Chef XL e kCook Multi Smart non ci sono**: restano sulla vecchia
piattaforma Kenwood World. L'APK di Kenwood Me contiene però codice di
migrazione degli account (`migration/LegacyUser`) e i protobuf `*_legacy`,
quindi in futuro potrebbero essere portati sulla nuova app.

## Autenticazione (Cognito)

```
POST https://cognito-idp.us-east-2.amazonaws.com/
Content-Type: application/x-amz-json-1.1
X-Amz-Target: AWSCognitoIdentityProviderService.InitiateAuth

{"ClientId": "44e3ff4fchrleuposu7ka0tjoh",
 "AuthFlow": "USER_PASSWORD_AUTH",
 "AuthParameters": {"USERNAME": "<email>", "PASSWORD": "<pwd>"}}
```

Risposta: `AuthenticationResult {AccessToken, IdToken, RefreshToken, ExpiresIn, TokenType}`.
Refresh: `AuthFlow=REFRESH_TOKEN_AUTH`, `AuthParameters.REFRESH_TOKEN`.
Esiste anche un flusso OAuth (hosted UI, `fresco://callback`, PKCE) per il login
social, che non è supportato.

**Da verificare:** se le API REST vogliono come Bearer l'`IdToken`
(l'integrazione usa questo, perché lo usa il WebSocket) o l'`AccessToken`.

## Host (ambiente production, regione us-east-2)

| Servizio | URL |
|---|---|
| API | `https://api.fresco-kitchenos.com/` |
| Utente/OAuth | `https://user.fresco-kitchenos.com/` |
| Media | `https://media.fresco-kitchenos.com/` |
| Notifiche | `wss://notifications.fresco-kitchenos.com/?idToken=<IdToken>` |
| Config | `https://configs.fresco-kitchenos.com/v1/...` |

## REST

| Metodo | Percorso | Note |
|---|---|---|
| GET | `user/` | `UserProfileDTO`: `user_id`, `email`, `devices[] {device_id, appliance {id, name, appliance_sku_id}}`, `non_connected_devices[]` |
| GET | `appliances/{id}` | profilo, `Accept: application/x.default+json;version=2` |
| POST | `cooking/execute` | `{command, device_id, appliance_module_idx, capability, composite_capabilities, ingredient_preset}` |
| POST | `user/unpair-device` | `{device_id}` |

Comandi (`KosCommand`): `kitchenos:Command:Start`, `StartStagedProgram`,
`Continue`, `Cancel`, `Update`, `Pause`, `Resume`, `Program`.

## WebSocket

Messaggi JSON con discriminatore (chiave non visibile, si presume `type`):

- `device_state_event`: `device_id`, `appliance_module_idx`,
  `state` (`kitchenos:DeviceState:Ready|Blocked|Paused|Updating|Offline|Programmed|Running|Restoring`),
  `execution` (`origin`: `manual`, `my-kitchen`, `guided-cooking`, `ingredient-preset`),
  `context {code, message, severity: info|warn|error|critical}`,
  `capability {reference_capability_id, settings[{reference_setting_id, value}], state {id, text, name, progress}}`.
  - `capability.state.id`: `kitchenos:CapabilityState:Waiting|Ready|Heating|Cooking|Venting|KeepWarm`
  - `progress.type`: `percentage {value}`, `timed {timer: elapsed|remaining, duration, started_at, offset, time_elapsed|time_remaining}`,
    `track {reference_unit_id, current, target}`, `continuous`
  - `value.type`: `numeric {amount, reference_unit_id}` (oppure `{metric, us_customary}`), `nominal {reference_value_id}`, `boolean {value}`
- `cooking_session_event`: `id`
- `ephemeral_event`: `title`, `text`, `media_type`, `url`

**Da verificare:** gli id esatti di setting e unità (l'integrazione li
riconosce cercando parole chiave come "temperature", "speed", "time" e "gram").
