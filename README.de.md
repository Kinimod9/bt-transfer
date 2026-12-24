<p align="right">
  <a href="README.md"><img src="./assets/lang-en.svg" alt="English" width="88" height="26"></a>&nbsp;<a href="README.de.md"><img src="./assets/lang-de-active.svg" alt="Deutsch" width="92" height="26"></a>
</p>

<div align="center">

<img src="./assets/banner.svg" alt="bt-transfer — Dateien unter Linux per Bluetooth senden und empfangen" width="100%">

<p>
  <img src="./assets/badge-python.svg" alt="Python 3" width="88" height="26">&nbsp;&nbsp;<img src="./assets/badge-linux.svg" alt="Linux" width="70" height="26">&nbsp;&nbsp;<a href="LICENSE"><img src="./assets/badge-license.svg" alt="MIT-Lizenz" width="107" height="26"></a>
</p>

<p>
  <sub><a href="#schnellstart">Schnellstart</a> · <a href="#das-fenster">Das Fenster</a> · <a href="#senden">Senden</a> · <a href="#empfangen">Empfangen</a> · <a href="#funktionsweise">Funktionsweise</a> · <a href="#sicherheitshinweise">Sicherheitshinweise</a> · <a href="#fehlerbehebung">Fehlerbehebung</a></sub>
</p>

</div>

**Dateien per Bluetooth an ein Smartphone senden und von dort empfangen – im Terminal oder in einem
kleinen Fenster, ganz ohne zusätzliche Abhängigkeiten außer BlueZ und PyGObject.**

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>📤 bt_send.py</h3>
      Sendet eine oder mehrere Dateien an ein <b>gekoppeltes Gerät</b>, ausgewählt per Adresse oder
      Namensbestandteil. Zeigt den Fortschritt an, wartet bis das Smartphone angenommen hat, und
      der <b>Exit-Code zeigt, ob jede Datei angekommen ist</b> – praktisch für Skripte.
    </td>
    <td width="33%" valign="top">
      <h3>📥 bt_receive.py</h3>
      Nimmt vom Smartphone gesendete Dateien entgegen und legt sie in einem Ordner ab. Standardmäßig
      <b>nur von gekoppelten Geräten</b> (ein Filter, siehe <a href="#sicherheitshinweise">Sicherheitshinweise</a>),
      <b>überschreibt niemals</b> eine Datei und verliert auch bei vielen Fotos auf einmal nichts.
      Läuft als systemd-Benutzerdienst.
    </td>
    <td width="33%" valign="top">
      <h3>🪟 bt_transfer_gui.py</h3>
      Ein <b>kleines GNOME-Fenster</b> (GTK 4 + libadwaita) für beides: Gerät wählen, Dateien
      auswählen oder hineinziehen, den Fortschritt jeder Datei verfolgen. Ein zweiter Reiter
      schaltet den Empfangsdienst ein und aus und listet die zuletzt empfangenen Dateien auf.
      Deutsch oder Englisch, je nach Systemsprache.<br><br>
      <a href="#das-fenster">→ Das Fenster</a>
    </td>
  </tr>
</table>

## Schnellstart

```bash
# Debian/Ubuntu. Anderswo: BlueZ, dessen obexd und PyGObject über die eigene Distribution installieren
sudo apt install bluez bluez-obexd python3-gi

git clone https://github.com/Kinimod9/bt-transfer.git
cd bt-transfer

python3 bt_send.py --list                    # gekoppelte Geräte anzeigen
python3 bt_send.py phone photo.jpg notes.pdf # senden (auf dem Smartphone annehmen)
python3 bt_receive.py                        # empfangen nach ~/Bluetooth, Strg+C zum Beenden
```

Das Smartphone zuerst koppeln (Systemeinstellungen oder `bluetoothctl`: `scan on`,
`pair <Adresse>`, `trust <Adresse>`).

## Das Fenster

<table>
  <tr>
    <td width="50%"><img src="./assets/screenshot-send.png" alt="Reiter Senden: Gerät, drei Dateien, eine gesendet, eine bei 48 %"></td>
    <td width="50%"><img src="./assets/screenshot-receive.png" alt="Reiter Empfangen: Dienst aktiv, Zielordner, zuletzt empfangene Dateien"></td>
  </tr>
</table>

```bash
python3 bt_transfer_gui.py                 # oder direkt mit Dateien: python3 bt_transfer_gui.py photo.jpg
```

- **Senden:** Gerät auswählen, Dateien ins Fenster ziehen oder *Dateien wählen …* anklicken, dann
  *Senden an …* und auf dem Smartphone bestätigen. Jede Datei zeigt *gesendet*, *abgelehnt oder
  fehlgeschlagen* (Grund im Tooltip) oder *Zeitüberschreitung*; *Abbrechen* stoppt die Übertragung.
  Zum Senden wird `bt_send.py` aufgerufen, sodass sich Fenster und Terminal identisch verhalten.
  Neu gekoppelte Geräte erscheinen automatisch.
- **Empfangen:** Zeigt an, ob der Empfangsdienst läuft (Schalter = `systemctl --user start/stop`),
  den Zielordner und die neuesten Dateien; neue Dateien erscheinen von selbst, und während der
  Reiter *Senden* geöffnet ist, weist eine kurze Meldung auf neue Eingänge hin. Ein zweiter
  Schalter, *Von allen Geräten annehmen*, erlaubt auch fremden Geräten das Senden (standardmäßig
  aus; siehe [Sicherheitshinweise](#sicherheitshinweise)). Das eigentliche Empfangen übernimmt der
  Dienst – richte ihn zuerst ein ([Als Dienst ausführen](#als-dienst-ausführen)).
- **Farben:** Blau für Aktionen und Fortschritt, Grün für Erfolg, Rot nur für Fehler – unabhängig
  von der System-Akzentfarbe, im hellen wie im dunklen Design.
- Benötigt **GTK 4.12+ und libadwaita 1.6+** (Debian/Ubuntu: `sudo apt install gir1.2-adw-1`).

Ins Anwendungsmenü aufnehmen (die `.desktop`-Datei benötigt den vollständigen Pfad):

```bash
cp io.github.kinimod9.BtTransfer.desktop ~/.local/share/applications/
sed -i "s|/path/to/bt-transfer|$PWD|" ~/.local/share/applications/io.github.kinimod9.BtTransfer.desktop
```

Optionale Einstellungen in `~/.config/bt-transfer/gui.json` (das letzte Gerät merkt sich das
Fenster selbst):

```json
{ "service": "bt-receive.service", "receive_dir": "~/Bluetooth" }
```

`receive_dir` ist nur nötig, wenn es vom `--dir` des Dienstes abweicht; `service` nur, wenn deine
Unit anders heißt.

## Senden

```text
bt_send.py --list
bt_send.py [--timeout S] DEVICE FILE [FILE ...]
```

| Argument | Bedeutung |
|---|---|
| `DEVICE` | Bluetooth-Adresse (`AA:BB:CC:DD:EE:FF`) oder Teil des Namens eines gekoppelten Geräts (`phone`, Groß-/Kleinschreibung egal; muss eindeutig genau ein Gerät treffen) |
| `FILE` | eine oder mehrere Dateien; sie werden nacheinander über dieselbe Verbindung gesendet |
| `--timeout S` | Wartezeit in Sekunden pro Datei, **einschließlich der Zeit zum Antippen von „Annehmen“ auf dem Smartphone** (Standard 120) |
| `--list` | gekoppelte Geräte auflisten und beenden |

Ausgabe:

```text
[1/2] photo.jpg (2.1 MB) -> AA:BB:CC:DD:EE:FF - accept it on the device
   48 %  1.0 MB of 2.1 MB
  complete
[2/2] notes.pdf (103.2 KB) -> AA:BB:CC:DD:EE:FF - accept it on the device
  complete
2 of 2 sent
```

Exit-Code: **0** jede Datei `complete` · **1** eine Datei ist fehlgeschlagen, wurde abgelehnt, hat
das Zeitlimit überschritten oder das Gerät war nicht erreichbar · **2** fehlerhafter Aufruf (Datei
existiert nicht, kein passendes Gerät).

> [!TIP]
> Die allererste Verbindung nach längerer Pause schlägt manchmal mit *Timed out waiting for
> response* fehl. Führe den Befehl einfach noch einmal aus.

## Empfangen

```text
bt_receive.py [--dir DIR] [--allow MAC ...] [--any] [--settings FILE] [--cache-dir DIR]
```

| Option | Bedeutung |
|---|---|
| `--dir DIR` | Zielordner für empfangene Dateien (Standard `~/Bluetooth`) |
| `--allow MAC` | nur von diesem Gerät annehmen **statt** von allen gekoppelten Geräten (es muss nicht gekoppelt sein); für mehrere Geräte wiederholen |
| `--any` | von **jedem** Gerät annehmen, das sich verbinden kann – nicht empfohlen |
| `--settings FILE` | `{"accept_from_any_device": true}` in dieser Datei wirkt wie `--any`; wird bei jedem Push neu gelesen und lässt sich so ohne Neustart umschalten – der Schalter *Von allen Geräten annehmen* im Fenster schreibt diese Datei (Standard `~/.config/bt-transfer/receive.json`; fehlend oder unlesbar = aus) |
| `--cache-dir DIR` | eigener Empfangsordner von obexd (Standard `~/.cache/obexd`; nur ändern, wenn obexd mit `--root` läuft) |

Ohne `--allow` oder `--any` werden Dateien nur von **Geräten angenommen, die mit diesem Rechner
gekoppelt sind**; alles andere wird abgewiesen.

Ausgabe, eine Zeile pro Ereignis:

| Zeile | Bedeutung |
|---|---|
| `ACCEPT: photo.jpg` | obexd darf die Datei entgegennehmen |
| `DONE: photo.jpg (2104381 bytes)` | die Datei liegt im Zielordner |
| `DONE: photo.jpg ... -> stored as photo_2.jpg` | eine *andere* Datei mit diesem Namen existierte bereits |
| `... same content already there ..., not stored twice` | dieselbe Datei (SHA-256) war bereits vorhanden |
| `RECOVERED: ...` | eine im obexd-Cache verbliebene Datei wurde nachträglich übernommen (siehe unten) |
| `REJECT: AA:BB:... (paired devices)` | Absender nicht erlaubt, Push abgewiesen |
| `ERROR: ...` | etwas ist schiefgelaufen; die Datei bleibt im Cache erhalten |

### Als Dienst ausführen

Damit der Rechner jederzeit empfangsbereit ist:

```bash
mkdir -p ~/.local/bin ~/.config/systemd/user
cp bt_receive.py ~/.local/bin/ && chmod +x ~/.local/bin/bt_receive.py
cp bt-receive.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now bt-receive
journalctl --user -u bt-receive -f        # live verfolgen, was ankommt
```

Optionen gehören in die `ExecStart=`-Zeile der Service-Datei.

> [!IMPORTANT]
> obexd akzeptiert nur **einen** Agenten. Wenn die eigene Bluetooth-Dateifreigabe deiner
> Desktop-Umgebung eingeschaltet ist oder ein anderer Empfänger läuft, beendet sich
> `bt_receive.py` mit *Another obexd agent is already registered*. Schalte den anderen zuerst ab.

## Funktionsweise

Beide Skripte sprechen über den Sitzungs-D-Bus mit **obexd**, dem OBEX-Teil von BlueZ. Root-Rechte
sind nicht nötig.

**Senden.** `bt_send.py` erstellt eine OPP-Sitzung (`org.bluez.obex.Client1.CreateSession`), ruft
für jede Datei `ObjectPush1.SendFile` auf und lauscht auf die `Status`-Signale der Übertragung.
Zwei Stolperfallen, die es dabei vermeidet:

- **Eine D-Bus-Verbindung für alles.** obexd beendet eine Sitzung, sobald sich die Verbindung
  schließt, die sie erstellt hat. Ein Shell-Skript mit je einem `gdbus call` pro Schritt scheitert
  daher bei `SendFile` mit *UnknownObject*.
- **Signale statt Polling.** obexd entfernt das Transfer-Objekt unmittelbar nach `complete` *und*
  nach `error`. Durch Abfragen des Status lassen sich Erfolg und Fehler nicht unterscheiden; mit
  dem Signal `PropertiesChanged` schon.

**Empfangen.** Ohne Agenten lehnt obexd jede eingehende Datei ab – das Smartphone meldet dann nur
„fehlgeschlagen“. `bt_receive.py` registriert sich als Agent (`AgentManager1.RegisterAgent`),
beantwortet jedes `AuthorizePush` und verschiebt fertige Dateien aus dem obexd-Cache in deinen
Ordner. Details, die erst durch echte Fehler im Alltag ans Licht kamen:

- **Stapelübertragungen.** obexd nutzt *ein* Transfer-Objekt pro Verbindung und verwendet es für
  jede Datei eines Stapels wieder; `complete` ist deutlich kürzer als eine Sekunde sichtbar, bevor
  die nächste Datei startet. Das Skript sichert die vorherige Datei deshalb bereits, sobald obexd
  auf demselben Objekt die nächste anfragt, statt sich darauf zu verlassen, `complete` zu erwischen.
- **Kein Überschreiben.** obexd öffnet Dateien mit `O_TRUNC`; eine liegengebliebene Datei gleichen
  Namens im Cache würde leer überschrieben, daher bekommen neue Dateien dort einen freien Namen. Im
  Zielordner werden Dateien mit `os.link` verschoben (schlägt fehl, wenn der Name existiert) statt
  mit `rename` (ersetzt stillschweigend).
- **Sicherheitsnetz.** Eine Datei im Cache, die zu keinem laufenden Transfer gehört und sich seit
  15 s nicht geändert hat, wird als `RECOVERED` übernommen. Dateien, in die noch geschrieben wird,
  werden niemals angerührt.
- **Neustarts von obexd.** obexd vergisst seinen Agenten bei einem Neustart und würde danach alles
  ablehnen. Das Skript beobachtet den Bus-Namen von obexd und beendet sich, sobald dieser
  verschwindet; das `Restart=always` des Dienstes startet es neu und es registriert sich erneut.
- **Absenderprüfung.** Bei jedem Push liest das Skript die Absenderadresse
  (`Transfer1.Session` → `Session1.Destination`) und fragt bei bluetoothd nach, ob dieses Gerät
  gekoppelt ist. Ein abgewiesener Push erhält `org.bluez.obex.Error.Rejected` – die einzige Antwort,
  die obexd als „Nein“ wertet: Bei jedem anderen Fehler und wenn der Agent nicht innerhalb von 60 s
  antwortet, *akzeptiert* obexd die Datei. Deshalb antwortet das Skript noch vor dem Protokollieren
  und lehnt ab, sobald irgendetwas schiefläuft.

## Sicherheitshinweise

- **Die Absenderprüfung ist ein Filter, keine Authentifizierung.** BlueZ bietet Object Push ohne
  Authentifizierung oder Verschlüsselung an (`BT_IO_SEC_LOW` in `src/profile.c`); die
  Absenderadresse ist also nur das, was das andere Gerät angibt. Das hält zufällige Pushes von
  Fremden in der Nähe ab; ein Gerät, das die Adresse deines gekoppelten Smartphones fälscht, kommt
  durch. Wenn das relevant ist, schalte Bluetooth aus oder stoppe den Empfänger, wenn du ihn nicht
  brauchst.
- **Standard: gekoppelte Geräte.** Jedes gekoppelte Gerät darf Dateien senden – behalte im Blick,
  womit du gekoppelt bist. `--allow` akzeptiert stattdessen nur die ausdrücklich genannten Geräte
  (sie müssen nicht gekoppelt sein).
- **`--any` akzeptiert Dateien von Fremden**, die sich verbinden können, solange Bluetooth aktiv
  ist. Verwende es möglichst gar nicht oder nur kurzzeitig. Dasselbe gilt für den Schalter *Von
  allen Geräten annehmen* im Fenster (schreibt `~/.config/bt-transfer/receive.json`): Schalte ihn
  danach wieder aus.
- Empfangene Dateien werden **nicht geprüft**: Eine `.sh`- oder `.desktop`-Datei landet genauso im
  Ordner wie ein Foto. Öffne unbekannte Dateien mit Vorsicht.
- Dateinamen vom Absender werden auf einen reinen Dateinamen reduziert (kein `../`), sodass nichts
  außerhalb des Zielordners geschrieben wird.
- Lässt sich der Absender nicht ermitteln (etwa bei einem ungewöhnlichen obexd), wird der Push
  abgewiesen.
- Ist das Skript länger als 60 s beschäftigt – in der Praxis nur, wenn es eine sehr große Datei in
  einen Ordner auf einem **anderen Laufwerk** kopiert (`--dir` auf einem USB-Stick) –, wartet obexd
  nicht länger und nimmt einen zwischenzeitlichen Push ohne Rückfrage an. Lege `--dir` auf
  demselben Laufwerk wie dein Home-Verzeichnis ab.
- Wurde obexd selbst mit `--auto-accept` (`-a`) gestartet, akzeptiert es jeden Push **ohne einen
  Agenten zu fragen** – die Absenderprüfung läuft dann nie. Prüfen mit
  `systemctl --user cat obex.service`.

## Fehlerbehebung

| Problem | Lösungsversuch |
|---|---|
| `cannot connect ... Timed out waiting for response` | erneut versuchen; Smartphone-Bildschirm an, Bluetooth an, in Reichweite |
| `cannot connect ... ServiceUnknown` | obexd fehlt: installieren (`bluez-obexd` unter Debian/Ubuntu) |
| das Smartphone meldet sofort einen Fehler | Kopplung auf beiden Seiten entfernen und neu koppeln |
| `REJECT: ... (paired devices)` | der Absender ist nicht mit diesem Rechner gekoppelt – koppeln oder `--allow` nutzen |
| `Another obexd agent is already registered` | die Dateifreigabe der Desktop-Umgebung oder den anderen Empfänger ausschalten |
| eine empfangene Datei fehlt | in `~/.cache/obexd/` nachsehen; das Sicherheitsnetz verschiebt sie nach 15 s |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Die Tests benötigen weder Bluetooth noch D-Bus: Ein nachgebautes obexd spielt Stapelübertragungen,
doppelte Dateinamen, liegengebliebene Dateien und die Absenderprüfung durch.

## Getestet mit

- Ubuntu 26.04, BlueZ 5.85, Python 3.14, PyGObject 3.56, GLib 2.88, GTK 4.22
- das Fenster (libadwaita 1.9): auf einer Headless-GNOME-Shell mit einer Attrappe für `bt_send.py`
  (Ergebnis je Datei, Abbrechen, Dienststatus, automatisch erscheinende neue Dateien, Schalter
  *alle Geräte*, heller und dunkler Modus)
- ein Android-Smartphone (Samsung Galaxy), gekoppelt und als vertrauenswürdig eingestuft: Senden
  einer Datei per Namensbestandteil, aus dem Terminal und aus dem Fenster; Empfangen von Fotos mit
  der standardmäßigen Prüfung auf gekoppelte Geräte, auch mit `bt_receive.py` als
  systemd-Benutzerdienst; Starten und Stoppen dieses Dienstes über den Schalter im Fenster
- die Empfangslogik ist seit November 2026 als deutschsprachiger Vorgänger dieses Skripts im
  täglichen Einsatz (ohne die hier neu hinzugekommene Absenderprüfung). Diese Version lief zudem
  gegen ein simuliertes obexd auf einem privaten D-Bus – Stapelübertragungen, doppelte Namen,
  liegengebliebene Dateien, hängende Transfers, obexd-Neustarts, abgewiesene Absender; diese
  Testumgebung ist nicht Teil dieses Repositorys

## Über das Projekt

Entwickelt von [Kinimod9](https://github.com/Kinimod9) mit Unterstützung von **Claude** (Anthropic).

## Lizenz

[MIT](LICENSE)
