# Publisering

## 1. Sett inn GitHub-brukernavnet ditt

```bash
grep -rl GITHUB_BRUKER --exclude=PUBLISERING.md . | xargs sed -i 's/GITHUB_BRUKER/dittbrukernavn/g'
```

(På Mac: `sed -i ''`. På Windows: søk og erstatt i editoren, i `manifest.json` og `README.md`.)

## 2. Opprett repo og første release

1. Offentlig GitHub-repo med navnet `effektstyring`.
2. Legg til beskrivelse og topics (`home-assistant`, `hacs`, `integration`), og ha Issues slått på.
3. Last opp alle filene, inkludert den skjulte mappen `.github`.
4. Vent til alle jobbene under **Actions** er grønne.
5. **Releases → Draft a new release**, tag `v2.7.0`. En tag alene holder ikke.

Repoet kan nå legges til i HACS som *custom repository*.

## 3. Inn i standardlisten i HACS (valgfritt)

Lag en pull request mot https://github.com/hacs/default og legg `dittbrukernavn/effektstyring`
alfabetisk i filen `integration`. Bare eier eller hovedbidragsyter kan sende den.
Behandlingen kan ta flere måneder. Krav: https://hacs.xyz/docs/publish/include

## Nye versjoner

Øk `version` i `manifest.json`, push, og lag en ny release.

## Nye versjoner

Utgivelser lages automatisk: når `version` i `custom_components/effektstyring/manifest.json` endres på `main`
og testene og hassfest består, lager GitHub-handlingen versjonsmerket `vX.Y.Z` og en utgivelse med
endringsliste. HACS ser den nye versjonen og tilbyr oppdatering i Home Assistant.

Krever **Settings → Actions → General → Workflow permissions → Read and write permissions**.
