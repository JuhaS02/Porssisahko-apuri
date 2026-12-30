# Pilvi-infran harjoituspohja

Tämä kansio tekee Pörssisähkö-apurista **pilvivalmiin**. Koko infrastruktuuri on
kuvattu koodina (Terraform), ja sen voi rakentaa ja purkaa kolmella tasolla:

| Taso | Missä | Maksaa | Tarvitsee |
|---|---|---|---|
| 1. Kontti | omalla koneella | ei mitään | Docker Desktop |
| 2. Paikallinen AWS | omalla koneella, LocalStack-emulaattori | ei mitään | + Terraform, AWS CLI, ilmainen LocalStack-tili |
| 3. Oikea AWS | Amazonin pilvessä | käytännössä ~0 €, mutta vaatii AWS-tilin ja maksukortin | + AWS-tili |

Tasot 1 ja 2 riittävät infran opetteluun. Tasoa 3 ei tarvitse koskaan tehdä,
mutta pohja on valmis siihenkin.

> **Kustannusturva:** Ajastus on oletuksena *pois päältä* (`schedule_enabled = false`).
> Vaikka rakentaisit kaiken oikeaan AWS:ään, mikään ei käynnisty itsestään ennen kuin
> laitat sen päälle. `terraform destroy` poistaa kaiken.

---

## Arkkitehtuuri

```
 EventBridge Scheduler            "herätyskello": klo 15.05–17.45 joka 20. minuutti, Suomen aikaa
        │  (IAM-rooli: saa käynnistää funktion, ei muuta)
        ▼
 Lambda-funktio  ─────────────►  porssisahkoa.fi / porssisahko.net   (hinnat)
 lambda_handler.py
        │── S3-ämpäri ............ subscribers.json, state.json (milloin viimeksi lähetetty)
        │── SSM Parameter Store .. SMTP-salasana salattuna
        │── SMTP ................. Gmail (oikea) / Mailpit (harjoitus) ──► tilaajat
        ▼
 CloudWatch Logs + hälytys ──► SNS ──► sinun sähköpostisi, jos jokin epäonnistuu
```

Funktio ajetaan iltapäivällä useita kertoja, koska huomisen hinnat julkaistaan noin
klo 14.15, mutta joskus myöhässä. Jokainen ajo tarkistaa ensin `state.json`:sta,
onko päivän viesti jo lähetetty. Siksi viesti lähtee vain kerran päivässä. Tätä
kutsutaan **idempotenssiksi**: saman asian voi tehdä monta kertaa ilman sivuvaikutuksia.

### Mikä tiedosto opettaa mitä

| Tiedosto | Käsite |
|---|---|
| `Dockerfile`, `docker-compose.yml` | kontit, kuvat, verkot, ympäristömuuttujat |
| `infra/versions.tf` | providerit, versiolukitus, oletustagit, (etä)tila |
| `infra/variables.tf`, `infra/envs/*.tfvars` | parametrit, oletusarvot, validointi, ympäristöt |
| `infra/storage.tf` | S3, julkisen pääsyn esto, versiointi, elinkaarisäännöt, salaus |
| `infra/secrets.tf` | salaisuuksien hallinta: miksi salasana ei kuulu Terraformiin |
| `infra/iam.tf` | roolit ja vähimpien oikeuksien periaate |
| `infra/lambda.tf` | serverless, paketointi, lokien säilytysaika |
| `infra/schedule.tf` | ajastus aikavyöhykkeineen, uudelleenyritykset |
| `infra/monitoring.tf` | metriikat, hälytykset, valinnaiset resurssit (`count`) |
| `infra/github_oidc.tf` | CI/CD ilman pysyviä avaimia (OIDC) |
| `.github/workflows/` | testit, `terraform validate`, julkaisuputki |
| `lambda_handler.py`, `storage.py` | sama koodi toimii työpöydällä ja pilvessä |

---

## Asennettavat työkalut (kaikki ilmaisia)

Windowsissa PowerShelliin:

```powershell
winget install Docker.DockerDesktop      # käynnistä asennuksen jälkeen kerran
winget install Hashicorp.Terraform
winget install Amazon.AWSCLI
py -m pip install -r requirements-dev.txt   # pytest, moto, tflocal, awslocal
```

Avaa uusi PowerShell-ikkuna asennusten jälkeen, jotta komennot löytyvät.
Tarkista: `docker --version`, `terraform -version`, `aws --version`.

---

## Taso 0: testit (ei tarvitse mitään asennettavaa)

```powershell
py -m pytest -q
```

`tests/test_cloud.py` ajaa pilvifunktion **valekonetta vasten** (kirjasto *moto*
matkii S3:a ja SSM:ää Pythonin sisällä). Lue testi: se kertoo, miten funktion pitää
käyttäytyä (lähettää kerran päivässä, odottaa huomisen hintoja, epäonnistuu
näkyvästi).

---

## Taso 1: kontti ja valepostipalvelin

```powershell
docker compose up -d mailpit        # postipalvelin, joka ei lähetä mitään eteenpäin
docker compose run --rm --build app # aja päivän lähetys kerran kontissa
```

Avaa http://localhost:8025, niin näet kontin lähettämät viestit esimerkkitilaajille
(`examples/subscribers.example.json`).

**Mitä tapahtui:** `docker compose` rakensi `Dockerfile`:n mukaan kuvan, käynnisti
siitä kontin samaan verkkoon Mailpitin kanssa ja antoi asetukset
ympäristömuuttujina (`PORSSI_SMTP_HOST=mailpit` jne.). Kontti tunsi palvelimen
nimellä `mailpit`, koska ne ovat samassa Docker-verkossa.

Harjoitukset:
1. Aja `docker compose run --rm app --prices`. Mitä tapahtuu ja miksi? (Vihje: `ENTRYPOINT` ja `CMD` Dockerfilessä.)
2. Lisää esimerkkitiedostoon kolmas tilaaja ja aja uudelleen.
3. Kiinnitä kuvien versiot (`axllent/mailpit:latest` → tarkka versio). Miksi se on hyvä tapa?

---

## Taso 2: koko AWS-infra omalla koneella (LocalStack)

LocalStack matkii AWS:ää koneellasi. Maaliskuusta 2026 alkaen se vaatii
**ilmaisen Hobby-tilin** (ei-kaupalliseen käyttöön):

1. Luo tili osoitteessa https://app.localstack.cloud ja kopioi sieltä *auth token*.
2. Aseta se ympäristömuuttujaksi ja käynnistä:

```powershell
$env:LOCALSTACK_AUTH_TOKEN = "liitä-token-tähän"
docker compose --profile aws up -d     # LocalStack + Mailpit
```

### Rakenna infra

```powershell
py scripts\build_lambda.py            # tekee build\lambda.zip
cd infra
tflocal init                          # lataa providerit
tflocal plan  -var-file=envs/local.tfvars   # NÄYTTÄÄ mitä tehtäisiin – lue tämä!
tflocal apply -var-file=envs/local.tfvars   # tekee sen (vastaa: yes)
```

`tflocal` on tavallinen Terraform, joka on ohjattu LocalStackiin. Oikeassa AWS:ssä
sama koodi ajetaan komennolla `terraform`.

### Käytä sitä

```powershell
$BUCKET = tflocal output -raw bucket_name
awslocal s3 cp ..\examples\subscribers.example.json "s3://$BUCKET/subscribers.json"
awslocal lambda invoke --function-name porssisahko-apuri-daily `
    --cli-binary-format raw-in-base64-out --payload file://../examples/force.json out.json
Get-Content out.json                   # {"result": "sent", "sent": 2, ...}
awslocal logs tail /aws/lambda/porssisahko-apuri-daily
```

Viestit näkyvät taas osoitteessa http://localhost:8025. Nyt ne lähti
"pilvessä" ajettu funktio, joka luki tilaajat S3:sta.

Kokeile vielä ajastusta: LocalStack osaa laukaista ajastuksen heti, odottamatta kelloa:

```powershell
$ARN = tflocal output -raw schedule_arn
Invoke-RestMethod -Method Post "http://localhost:4566/_aws/scheduler/schedules/$ARN/trigger"
```

### Pura kaikki

```powershell
tflocal destroy -var-file=envs/local.tfvars
docker compose --profile aws down
```

Rakenna ja pura niin monta kertaa kuin haluat. Juuri tätä infra koodina tarkoittaa.

### Harjoitukset (helposta vaikeaan)

1. **Plan-lukutaito:** muuta `log_retention_days` 7:ään ja aja `plan`. Mitä Terraform aikoo muuttaa ja mitä se jättää rauhaan?
2. **Ajastus päälle:** aseta `schedule_enabled = true` tiedostossa `envs/local.tfvars`, aja `apply` ja katso `tflocal output schedule_state`.
3. **Uusi muuttuja:** tee muuttuja `lambda_memory_mb` ja käytä sitä `lambda.tf`:ssä kovakoodatun 256:n sijaan.
4. **Salaisuus:** aseta salasana: `awslocal ssm put-parameter --name /porssisahko-apuri/smtp-password --type SecureString --overwrite --value testi`. Aja `apply` uudelleen. Miksi Terraform ei yritä palauttaa arvoa `CHANGE_ME`:ksi? (Vihje: `lifecycle` tiedostossa `secrets.tf`.)
5. **Tilatiedosto:** avaa `infra/terraform.tfstate` tekstieditorissa. Mitä kaikkea sinne on tallentunut? Miksi sitä ei saa laittaa Gitiin?
6. **IAM:** poista `iam.tf`:stä `s3:PutObject`-oikeus. Oikeassa AWS:ssä funktio kaatuisi `AccessDenied`-virheeseen kirjoittaessaan `state.json`:ia. Mitä silloin tapahtuisi lähetyksille? (LocalStack ei oletuksena valvo oikeuksia, joten tämä on ajatusharjoitus.)
7. **Moduuli:** siirrä S3-ämpärin resurssit omaksi moduulikseen (`infra/modules/bucket/`).
8. **DynamoDB:** korvaa `state.json` DynamoDB-taululla. Tarvitset uuden resurssin, IAM-oikeudet ja muutoksen `storage.py`:hin.

---

## CI GitHubissa (ilmainen)

Kun viet projektin **yksityiseen** GitHub-säilöön, `.github/workflows/ci.yml` ajaa
jokaisella pushilla:
- testit
- `terraform fmt -check` ja `terraform validate`
- Lambda-paketin rakennuksen (ladattavissa Actions-välilehdeltä)

Mikään näistä ei koske AWS:ään. `deploy.yml` ei tee mitään ennen kuin olet tehnyt
tason 3 ja asettanut GitHubiin sen muuttujat.

Harjoitus: riko tahallaan sisennys jossain `.tf`-tiedostossa, puske, ja katso CI:n
punainen rasti. Korjaa ajamalla `terraform fmt -recursive`.

---

## Taso 3 (valinnainen): oikea AWS

Tee tämä vain, jos haluat. Ennen kuin rakennat mitään:

1. **Luo AWS-tili** ja laita **pääkäyttäjälle (root) monivaiheinen tunnistautuminen (MFA)**.
2. **Budjettihälytys:** Billing → Budgets → luo esim. 1 €:n kuukausibudjetti sähköpostihälytyksellä.
3. **Älä käytä pääkäyttäjää työhön.** Luo itsellesi käyttäjä (IAM Identity Center tai IAM) ja kirjaudu sillä komentoriville: `aws configure sso` tai `aws configure`.
4. Tarkista ajantasaiset ilmaistason ehdot AWS:n sivuilta. Tällä käytöllä (muutama funktion ajo päivässä, yksi pieni tiedosto) kulut ovat lähellä nollaa, mutta budjettihälytys on silti pakollinen turva.

Sitten:

```powershell
cd infra
copy envs\aws.tfvars.example envs\aws.tfvars    # täytä omat tiedot
terraform init
terraform plan  -var-file=envs/aws.tfvars
terraform apply -var-file=envs/aws.tfvars
terraform output next_steps                     # tilaajat, salasana, testiajo
```

Kun haluat, että viestit alkavat lähteä joka päivä: `schedule_enabled = true` ja
`apply`. Silloin voit poistaa automaattilähetyksen työpöytäsovelluksesta.

Kun lopetat: `terraform destroy -var-file=envs/aws.tfvars`.

Jatkoharjoituksia oikeassa AWS:ssä:
- **Etätila:** siirrä `terraform.tfstate` S3:een (malli `versions.tf`:n kommentissa).
- **GitHub-julkaisu:** aseta `github_repository`, aja `apply` ja laita GitHubin
  Actions-muuttujiin `AWS_DEPLOY_ROLE_ARN`, `AWS_REGION` ja `LAMBDA_FUNCTION_NAME`.
  Sen jälkeen Actions → Deploy julkaisee uuden koodin ilman yhtäkään tallennettua avainta.
- **Hälytys:** aseta `alarm_email`, vaihda salasanaparametriin väärä salasana, aja funktio ja odota hälytysviestiä.

---

## Sanasto

- **Infra koodina (IaC):** palvelimet ja palvelut kuvataan tiedostoissa, ja työkalu rakentaa ne. Ympäristön voi tehdä uudelleen samanlaisena milloin vain.
- **Tila (state):** Terraformin muistikirja siitä, mitä se on rakentanut. Sisältää arkaluontoista tietoa.
- **Provider:** Terraformin liitännäinen tiettyyn palveluun (tässä AWS).
- **Lambda:** koodia, joka ajetaan vain pyydettäessä. Ei palvelinta, josta pitäisi huolehtia, eikä maksua, kun mitään ei ajeta.
- **IAM-rooli:** joukko oikeuksia, jonka palvelu "pukee päälleen".
- **ARN:** AWS-resurssin yksilöivä tunniste, esim. `arn:aws:s3:::ampärin-nimi`.
- **OIDC:** tapa todistaa henkilöllisyys lyhytikäisellä tokenilla pysyvän salasanan tai avaimen sijaan.
