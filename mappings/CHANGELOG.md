# Ändringslogg – mappings/

Format: datum, sedan ändringar per fil och task_id. Inga tider (`manual_time_minutes_per_unit`) eller material (`materials` / `material_suggestions`) är ändrade. Inga tasks är borttagna eller ihopslagna.

## 2026-12-11 – Formatfixar och fler patterns (branch `mappings/formatfix-och-patterns`)

Antal tasks före/efter: 139 / 139. Alla YAML-filer parsar med `yaml.safe_load`.
Regressionstest: `tests/test_mapping_patterns.py` (53 fraser mot riktiga `interpret_free_text`; 27/53 rätt före, 53/53 efter). Alla 716 körda kontrollfraser (varje befintligt pattern + 113 extra) gav samma task före/efter, utom 17 som blev rätt.

### mappings/badrum.yaml

- `(hela filen)` – **Formatfix:** Borttagen dubbel/oavsiktlig nyckel "tasks:" (gav en null-post i tasks-dicten; inga tasks försvann)
- `installera_downlights_badrum` – **Nya patterns:** `montera spotar i badrum`, `sätta upp spotar i badrummet`, `installera spotar i badrum`, `montera downlights i badrum`, `sätta in downlights i badrum`
- `flytta_uttag_badrum` – **Nya patterns:** `flytta uttaget i badrummet`, `flytta eluttag i badrum`
- `installera_rakapparatuttag` – **Nya patterns:** `sätta upp rakapparatuttag`, `sätta in rakapparatuttag`, `uttag för rakapparat`

### mappings/belysning.yaml

- `DRA-KABEL-UTEBELYSNING-I-MARK` – **Formatfix:** Pattern-rader som fastnat i notes borttagna ("dra kabel i mark till utebelysning" fanns redan som pattern)
- `DRA-KABEL-UTEBELYSNING-I-MARK` – **Nya patterns:** `dra kabel i mark`
- `INSTALLERA-SPOTLIGHT-TAK` – **Nya patterns:** `sätta upp spotar`, `montera spotar`, `installera spotar`, `sätta upp spottar`, `montera spottar`
- `installera_infallda_spotlights` – **Nya patterns:** `installera infällda spotar`, `sätta in downlights`, `montera downlights`
- `BYTA-LJUSKALLA` – **Nya patterns:** `byta lampa`, `byta lysrör`, `byta ljuskälla`
- `MONTERA-TAKLAMPA` – **Nya patterns:** `byta taklampa`, `byta ut taklampan`, `byta plafond`

### mappings/brytare_och_uttag.yaml

- `installera_dimmer` – **Nya patterns:** `byta brytare till dimmer`, `byta brytare mot dimmer`, `byta strömbrytare mot dimmer`
- `INSTALLERA-STROMBRYTARE-INFALLD` – **Nya patterns:** `montera strömbrytare`, `sätta in strömbrytare`, `sätta upp strömbrytare`, `installera ny strömbrytare`
- `INSTALLERA-APPARATDOSA-INFALLT` – **Nya patterns:** `montera apparatdosa i vägg`, `sätta in apparatdosa i vägg`, `infälld apparatdosa i vägg`
- `INSTALLERA-PLEJD-PUCK` – **Nya patterns:** `installera plejd`, `sätta in plejd puck`, `montera plejd`, `plejd puck bakom brytare`

### mappings/felsokning_och_service.yaml

- `(hela filen)` – **Formatfix:** Borttagen dubbel/oavsiktlig nyckel "tasks:" (gav en null-post i tasks-dicten; inga tasks försvann)
- `byta_automatsakringar` – **Formatfix:** Trasigt pattern "automatsäkringar (" -> "automatsäkringar"
- `montera_enkel_dosa` – **Nya patterns:** `byta trasig dosa`, `byta dosa`

### mappings/kok.yaml

- `byta_spis_ugn` – **Nya patterns:** `byta spis`, `byta ugn`, `byta ut spisen`, `byta ut ugnen`

### mappings/natverk_och_media.yaml

- `installera_rj45_uttag` – **Formatfix:** Hopklistrad rad delad i två patterns: "nätverksuttag cat6" + "installera rj45 uttag"
- `INSTALLERA-NATVERKSUTTAG-INFALLT` – **Formatfix:** 4 överblivna rader i filens slut (inuti notes) borttagna; de är exakta dubbletter av patterns i installera_rj45_uttag och lades därför inte till som patterns på INFALLT
- `INSTALLERA-NATVERKSUTTAG-INFALLT` – **Nya patterns:** `installera infällt nätverksuttag`, `montera infällt nätverksuttag`, `sätta in nätverksuttag i vägg`

### mappings/ovrigt.yaml

- `byta_dvargbrytare` – **Nya patterns:** `byta propp till dvärgbrytare`, `byta propp mot dvärgbrytare`, `byta proppar till dvärgbrytare`, `byta proppar mot dvärgbrytare`
- `byta_jordfelsbrytare` – **Nya patterns:** `byta jfb`
- `byta_skymningsrelä` – **Nya patterns:** `byte av skymningsrelä`, `byta skymningsvakt`
- `montera_timer_uttag` – **Nya patterns:** `uttag med timer`, `montera timeruttag`, `sätta in timeruttag`

### tests/test_mapping_patterns.py (ny)

- 53 realistiska fraser med förväntat task_id (och antal), körs mot den riktiga matchern `free_text_interpreter.interpret_free_text`.
- Vaktposter: inga pattern-rader som fastnat i `notes`, inga trasiga patterns, och alla tasks (utom testmomentet `atl_test_infallda_ror`) har minst 3 patterns.

### Medvetet INTE ändrat

- `MONTERA-BRANDVARNARE` (slutet av ovrigt.yaml) ligger fortfarande indragen under `FLYTTA-GRUPPER-NORMCENTRAL` och laddas därför inte. Patternen är identiska med `installera_brandvarnare` (installera/montera/sätta upp brandvarnare), så att göra den till en riktig task skulle ge en ren dubblett (15 mot 20 min). Se fråga 10.
- Dubbla `task_id` `felsokning_golvvarme` (badrum.yaml och felsokning_och_service.yaml), dubblettpatterns ("byta dvärgbrytare", "golvvärmen fungerar inte", "montera nätverksuttag") och interna dubbletter i `INSTALLERA-VAGGUTTAG-INFALLT` är orörda, eftersom det kräver att tasks slås ihop eller tas bort.
- "byta säkringsskåp" är inte tillagt (kräver beslut om ett eget centralbyte-moment).

## Öppna frågor till Robin

1. Vilka tider ska de nya momenten ha: centralbyte, tvättmaskin/torktumlare, golvvärme (läggning), utebelysning, trappkoppling, flytt av strömbrytare, dubbeluttag och värmepump?
2. Ska `felsokning_golvvarme` i badrum.yaml slås ihop med den i felsokning_och_service.yaml? Båda har 60 min och samma task_id.
3. Ska `INSTALLERA-SPOTLIGHT-TAK` vara kvar som allmänt moment, eller ska infällda och utanpåliggande spotlights skiljas åt? Tiderna är 30, 25 och 20 min.
4. Ska "sätta upp nytt vägguttag" vara 30 min (`INSTALLERA-VAGGUTTAG-INFALLT`) eller 45 min (`installera_nytt_vagguttag`)?
5. Ska nätverkskabel räknas per styck (75 min, `installera_ny_natverkskabel`) eller per meter (6 min, `DRA-NATVERKSKABEL`)?
6. "Märka upp central" ligger under `byta_automatsakringar` (60 min). Ska det vara ett eget moment?
7. "Byta säkringsskåp" betyder nog centralbyte. Ska det bli ett eget moment (och vilken tid), eller räknas det som `byta_sakring`?
8. Vilka artiklar ska de 19 saknade materialrefsen peka på i `knowledge/catalogs/material_ref_map.json`? Och ska `material_suggestions` (63 tasks) göras om till `materials` så att de kommer med i offerten?
9. Ska testmomentet `atl_test_infallda_ror` tas bort ur produktionsmappningen?
10. `MONTERA-BRANDVARNARE`: ta bort den (dubblett av `installera_brandvarnare`), eller ska den ersätta den med 15 min i stället för 20 min?
11. "dra kabel i mark" (utan "utebelysning") går nu till `DRA-KABEL-UTEBELYSNING-I-MARK` (6 min/m). Stämmer tiden även för kabel till t.ex. garage/uthus, eller behövs ett eget moment?
12. "byta dosa" och "byta trasig dosa" går till `montera_enkel_dosa` (25 min). Ska byte av dosa vara eget moment, och skiljer sig apparatdosa/takdosa/kopplingsdosa i tid?
13. `byta_automatsakringar` är i dag bred ("automatsäkringar" som ensamt ord träffar). Ska den begränsas till byte/märkning, så att t.ex. felsökning av automatsäkringar går till felsökningsmomenten?
