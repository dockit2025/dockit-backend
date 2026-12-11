# Material ref changelog

| Datum | Ref | Ändring | Källa |
|---|---|---|---|
| 2026-12-11 | EKLK-3G1.5 | Ny post → 0436801 (EXQ 3G1,5). EKLK är gammal beteckning för samma kabel. | Robin |
| 2026-12-11 | SPOTLIGHT-INF-TAK | Ny post → 7476929 (Zebra Downlight Jumbo Pro Switch 15W, Rexel GN 785 kr). Drivdon ingår ej. | Robin |
| 2026-12-11 | (prislista) | Ny knowledge/catalogs/price_catalog_rexel.json från Rexel_GN.txt 2026-12-10. Innehåller bara de 26 254 artiklar som saknas i Ahlsell- och Storel-listorna (get_price läser Rexel sist), för att hålla repot litet. Råfilen är inte incheckad. | Robin |
| 2026-12-11 | DRIVDON-700MA-25W-AVPA | Ny post → 7982424 (Zebra drivdon 25W 700mA av/på). Standard till Jumbo Pro. | Robin |
| 2026-12-11 | DRIVDON-700MA-25W-FASDIM | Ny post → 7982425 (drivdon 25W 700mA fasdim). För dimring. | Robin |
| 2026-12-11 | DRIVDON-700MA-25W-DALI | Ny post → 7982426 (drivdon 25W 700mA DALI/Push). | Robin |
| 2026-12-11 | VAGGUTTAG-INF-JORD | Ny post → 1820296 (Schneider vägguttag 2-v jordat infällt). Vanligaste uttaget. | Robin |
| 2026-12-11 | VAGGUTTAG-INF | Ändrad 1815229 (2-v ojordat Jussi) → 1820296 (2-v jordat). | Robin |
| 2026-12-11 | VAGGUTTAG-1V-JORD-INF | Ny post → 1820276 (vägguttag 1-v jordat infällt). | Robin |
| 2026-12-11 | VAGGUTTAG-UTV-2V-JORD | Ny post → 1820302 (vägguttag utv 2-v jord vit). | Robin |
| 2026-12-11 | VAGGUTTAG-UTV-1V-JORD | Ny post → 1820292 (vägguttag utv 1-v jord vit). | Robin |
| 2026-12-11 | VAGGUTTAG-2V-OJORD | Ny post → 1820294 (vägguttag 2-v ojordat). | Robin |
| 2026-12-11 | DOSA-UTV-2V-22MM | Ny post → 1820947 (dosa 2-vägsuttag 22 mm, gör infällt uttag utanpåliggande). | Robin |
| 2026-12-11 | (kandidater) | Ny knowledge/catalogs/material_ref_candidates.json: 27 refs med kandidat-E-nr, alla **obekräftad**. Ingen ändring i material_ref_map.json. | Dockit Material Bot (väntar på Robin) |
| 2026-12-11 | FK-1.5-BRUN | Ny post → 0400482 (FK 1.5 brun ECA R100). | Robin (via Projektledare) |
| 2026-12-11 | FK-1.5-BLA | Ny post → 0400472 (FK 1.5 ljusblå ECA R100). | Robin (via Projektledare) |
| 2026-12-11 | FK-1.5-GULGRON | Ny post → 0400492 (FK 1.5 gul/grön ECA R100). | Robin (via Projektledare) |
| 2026-12-11 | KANAL-PLAST, KABELKANAL-VIT | Behålls prissatta per styck (en längd). Mapping räknar om meter till antal längder. | Robin (via Projektledare) |

## Rabattbrev och nettopris (branch pricing/rabattbrev-netto)

| Datum | Del | Ändring | Källa |
|---|---|---|---|
| 2026-12-11 | src/services/rabattbrev.py | Importer för Rexels rabattbrev (`materialgrupp;rabatt;` och `artikel;rabatt;`, tiondels procent, latin-1/CRLF). Profil sparas i `knowledge/customers/<hantverkare>/discounts_rexel.json` (ignorerad av git). | Projektledare / Robin |
| 2026-12-11 | src/services/pricing.py | Ny `get_price_breakdown(craftsman_id, article_ref, wholesaler="rexel")`: brutto (Rexel GN), rabatt (artikel före grupp, annars 0 %), netto avrundat till 2 decimaler. `get_price` är oförändrad och ger fortfarande bruttopris. Påslag: hook `_apply_markup`, ännu utan effekt. | Projektledare / Robin |
| 2026-12-11 | src/services/rexel_gn.py | Läser Rexels fulla GN-lista (`knowledge/catalogs/raw/Rexel_GN_*.txt`, ej incheckad) för bruttopris och materialgrupp. Reserv: price_catalog_rexel.json. | – |
| 2026-12-11 | scripts/import_rabattbrev.py | CLI: `python scripts/import_rabattbrev.py --craftsman robin --group-file <fil>`. | – |
| 2026-12-11 | .gitignore | Regel `knowledge/customers/*/discounts_*.json`: rabattbrev är hantverkarspecifik, känslig data och får aldrig committas. | – |
| 2026-12-11 | craftsman_id i prisflödet | Nytt valfritt `craftsman_id` (QuoteDraftIn, MaterialDraftIn, material-parse, sandbox). Med craftsman_id prissätts materialrader via `pricing.price_quote_line`: fast kundpris (`customer_fixed`) → Rexel netto + påslag. Påslag: offert → slutkund → standard (`markup.json` per hantverkare, `Settings.default_markup_pct`). Brutto utan rabatt flaggas i `price_warning` ("rabatt saknas – kontrollera pris"). Utan craftsman_id är allt som förut. | Projektledare / Robin |
| 2026-12-11 | (prislistor) | Ahlsell-listan uppdaterad från EL_Excel.xlsx (149 810 artiklar, före 142 750; t.ex. 1820302 431 → 484 kr). Lagras nu slimmad och delad i `knowledge/catalogs/price_catalog_ahlsell_parts/part-1.json` … `part-4.json` (bara artikelnummer, GN, benämning, materialklass, enhet; 10,4 MB totalt, varje del högst 2,8 MB) i stället för enfilen price_catalog_ahlsell.json (28,9 MB), som tagits bort. Läses av `src/services/catalog_io.py` (pricing, articles, autocomplete, material-parse); verktyg: tools/ahlsell_excel_to_price_catalog.py. price_catalog_rexel.json räknad om mot den (tools/build_rexel_missing_catalog.py): 20 559 artiklar (före 26 254) som saknas hos Ahlsell och Storel. Alla priser är GN (brutto). | Robin (via Projektledare) |
| 2026-12-11 | EXQ-3G2.5 | Ändrad 0436810 → 0435930 (EXQ 3G2,5). Samma kabel i vanlig förpackning; det gamla numret finns inte längre i Ahlsells lista. Ger GN 109 kr. | beslut Projektledaren 2026-12-11 |
| 2026-12-11 | EXQ-5G1.5 | Ändrad 0436844 → 0435950 (EXQ 5G1,5). Samma kabel i vanlig förpackning; det gamla numret finns inte längre i Ahlsells lista. Ger GN 117 kr. | beslut Projektledaren 2026-12-11 |
| 2026-12-11 | rabattbrev saknas | Hantverkare utan rabattbrev får ingen radflagga. I stället sätts `price_notice` = "rabattbrev saknas – bruttopriser används" på offertnivå. Radflaggan "rabatt saknas – kontrollera pris" gäller bara när profil finns men gruppen saknas, eller artikeln ligger utanför Rexel. craftsman_id-prissättning gäller även material_draft. | beslut Projektledaren 2026-12-11 |
| 2026-12-11 | (öppen punkt) | På sikt ska grossistlistorna (Ahlsell, Rexel, Storel) laddas upp per hantverkare och inte ligga i git. Listorna i repot är en tillfällig standard. | Projektledaren |
| 2026-12-11 | (småmaterialpaket) | Ny `src/services/smamaterial.py`: klumpsumma per jobb för fästmaterial, skruv, plugg, clips m.m. Fältet `smamaterial_paket` ("small"/"medium"/"large"/null) på QuoteDraftIn, MaterialDraftIn och sandbox. Egen materialrad "Småmaterial (medium)", antal 1, `price_source: "smamaterial_paket"`. Standard small 150 / medium 300 / large 500 kr; hantverkarens egna belopp i `markup.json` (`smamaterial_paket`). Paketet får inget påslag som standard. | Robin (via Projektledare) |
| 2026-12-11 | (småmaterialpaket) | Paketet följer med när offerten sparas (`create_quote`) och uppdateras (`update_quote`). Högst en rad med ref `SMAMATERIAL-PAKET`: angiven storlek ersätter befintlig rad, `null`/"ingen" tar bort den, utelämnat fält behåller en befintlig paketrad i `lines`. Belopp 0 ger ingen rad. Beloppen är exklusive moms, som övriga priser. | Robin (via Projektledare) |
