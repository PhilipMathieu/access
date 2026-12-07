# S7e park sources: licences, terms and vintages

Retrieved 2026-12-06. Every downloaded file is pinned in `data/manifest.toml`
with its URL, SHA-256, size and retrieval date.

| Source | Pinned as | Licence / terms | Analysis and derived statistics | Public map tiles | Vintage |
|---|---|---|---|---|---|
| TPL ParkServe | not pinned | **Not read.** tpl.org (`/park-data-downloads`, `/keywords/parkserve`, `/terms-of-use`) returns HTTP 403 (Cloudflare) to automated clients. The download page asks users to accept a "Legal Disclosure and Terms of Use" first. | Unknown | Unknown: don't assume it is allowed | ParkServe Documentation, May 2026 (`parkserve.tpl.org/downloads/ParkServe_Documentation_2026.pdf`, read but not pinned) |
| NE Protected Open Space v1.2 | `nepos_v1_2_gdb`, `nepos_v1_2_metadata` | **CC BY 4.0** (Zenodo record 7764284, DOI 10.5281/zenodo.7764284) | Yes, with attribution | Yes, with attribution (Harvard Forest / Highstead, NE POS v1.2, CC BY 4.0) | Published 2023-03-23; data compiled May 2021 to March 2022. Maine state data dates from about May 2021; NCED from Aug 2020; PAD-US v2.1 |
| PAD-US 4.1 (Fee, Maine) | `padus41_maine_fee`, `padus41_metadata_fgdc` | **Public domain.** The FGDC metadata `accconst` reads "These data are in the public domain." `useconst` asks users to cite DOI 10.5066/P96WBCHS and disclaims liability. | Yes | Yes (cite USGS GAP, PAD-US 4.1) | Published 2025-03-31. Maine `Src_Date`: mostly 2021-04-16 (4,499 rows, Maine conserved lands); local parks 2023-05-15 (TPL ParkServe data share) |

## Notes

- **TPL ParkServe.** We did not work around the 403. The only TPL file we could fetch was the
  public documentation PDF. It says:
  - only `Park_Access` = 3 ("Open Access") meets ParkServe's criteria, and analyses should exclude every other value;
  - ParkServe holds no park data outside places that intersect a Census urban area, and recommends PAD-US for areas beyond that;
  - outside the 100 largest cities, the data is "mostly complete as of the initial 2018 development".

  To use ParkServe directly, someone has to open the download page in a browser, read the
  Terms of Use and save the file by hand.
- **ParkServe inside PAD-US.** 336 of the 6,609 PAD-US 4.1 Fee rows for Maine have
  `Agg_Src = TPL_PADUS4_0Fee_ParkServe_DataShare_05152023`. All of them are municipal parks
  with `Pub_Access = OA`, 3,368 GIS acres in total. They include Wainwright Sports Complex,
  Hickley Park, Kennedy Park and Franklin Pasture.

  NE POS v1.2 carries an older copy of the same parks through PAD-US v2.1: 198 Maine rows
  have `PolySource = PADUS v2.1` and `OrigSource_PADUS ... ParkServe_Parks`.

  USGS publishes PAD-US as public domain. Whether TPL's contribution keeps any TPL condition
  inside PAD-US is not stated in the PAD-US metadata. That should be confirmed with
  USGS GAP or TPL before ParkServe-derived polygons appear in public tiles.
- **PAD-US delivery.** The ScienceBase Maine state file is `PADUS4_1_State_ME_GDB_KMZ.zip`
  (238,154,663 bytes, item 6759abcfd34edfeb8710a004). ScienceBase serves it only through its
  JavaScript file manager, and the GraphQL download API asks for authorisation, so it was not
  fetched.

  Instead, we took a snapshot of the official USGS PAD-US 4.1 MapServer
  (`edits.nationalmap.gov/.../PAD_US_4_1/MapServer/0`, `State_Nm='ME'`, 6,609 rows, outSR
  26919). That service has only the **Fee** layer: no Easement, Designation or Proclamation
  layers. For parks, Fee is the relevant layer.
- **NE POS has no aggregate access field.** Its access columns are per source:
  `Access_StateGIS`, `Access_PADUS` and `Access_NCED`.

## Access mapping (source field -> allowed / none / unknown)

| Source | allowed | none | unknown |
|---|---|---|---|
| Conserved lands `PUB_ACCESS` | the committed pipeline mapping's `allowed` class (including the default "Contact landowner ...") | `none` class (including "Restricted - land owner permission required") | `unknown` and `restricted` classes |
| NE POS | first informative value of `Access_StateGIS` (same text rules as conserved lands), then `Access_PADUS`, then `Access_NCED` | as at left | all empty or "NA" -> unknown |
| PAD-US `Pub_Access` | OA (Open) | XA (Closed) | RA (Restricted) and UK (Unknown) |
| ParkServe `Park_Access` (mapping only; no data) | 3 (Open Access) | any other value | null |
| OSM `access` tag | absent or anything else | `private`, `no` | n/a |
