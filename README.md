# Huurradar

Controleert een paar huurwoningsites op nieuwe woningen en stuurt ze als pushmelding naar je telefoon via ntfy. Op werkdagen (maandag 05:00 tot en met vrijdag 23:59, Nederlandse tijd) elke 15 minuten, in het weekend elk uur.

## Instellingen
Alles staat onder **Settings** > **Secrets and variables** > **Actions** > tabblad **Secrets**:

- `NTFY_TOPIC`: de kanaalnaam van ntfy
- `HUURRADAR_FILTERS`: je filters op één regel, gescheiden door puntkomma's: maximale huur, minimale m², minimaal aantal slaapkamers, en de plaatsen gescheiden door komma's. Bijvoorbeeld `1500;60;2;rotterdam,den-haag`

Geheimen kun je niet teruglezen. Om iets aan te passen klik je op het potlood bij het geheim en vul je de hele regel opnieuw in.

Na een aanpassing slaat de eerstvolgende controle de huidige woningen op als startpunt, zonder melding.

## Testmelding
**Actions** > **Huurradar** > **Run workflow**, vink **Alleen een testmelding sturen** aan.

## Waarschuwingen
Mislukt een site drie controles achter elkaar, of geeft hij ineens geen woningen meer, dan krijg je een melding. Ook als hij het weer doet.

## Stoppen
**Actions** > **Huurradar** > drie puntjes > **Disable workflow**.
