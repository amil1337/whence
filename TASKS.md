# Dashboard UX, Telegram/Gmail bildirişləri və ümumi status popup — 8 dekabr 2026

**Status:** Tamamlandı (8 dekabr 2026).

- [x] **Choose from database** popup-unda artıq izlənən şirkətlərdən `"Already tracked"` yazısı silindi (yalnız daha tünd rəng və `disabled`), uyğunlaşdırma şirkət adı fərqli olsa belə normallaşdırılmış karyera linkinə görə aparıldı (`database.list_company_catalog` + `frontend/dashboard.js`), **Add** basılan kimi `"Saving…"` göstərilmədən popup dərhal bağlanır.
- [x] Masaüstündə `.workspace-sidebar` `position: fixed` edilərək səhifənin sonuna qədər scroll zamanı navbar ikonlarının tərpənməsi aradan qaldırıldı.
- [x] İstifadəçi adı ilkin HTML cavabına (`main.py`) yerləşdirildi və `sessionStorage` keşi əlavə edildi — refresh zamanı placeholder flash olmadan dərhal görünür.
- [x] Səhifədaxili rutin `"Loading…"`, `"Saving…"`, `"1 added"`, `"Deleted…"` və köməkçi tip mesajları təmizləndi; əvəzinə **Scan progress** dizaynında dairəvi ikonlu ümumi floating status popup (`#status-toast`) əlavə edilərək bütün əməliyyatlara bağlandı.
- [x] **Automatic alerts** scan intervalı 1, 2 və 3 gün (`Every day`, `Every 2 days`, `Every 3 days` — `24/48/72` saat) olaraq yeniləndi, `alert_schedule` üçün avtomatik sxem miqrasiyası əlavə edildi.
- [x] Gmail göndərişi `certifi` SSL konteksti, `587` (STARTTLS) + `465` (SMTP_SSL) fallback və ətraflı xəta loqlaması ilə gücləndirildi.
- [x] Ayarlar saxlanılanda dərhal avtomatik skan başlamaması üçün `next_run_at` seçilən interval qədər irəli təyin edildi; hər manual skan tamamlandıqda isə aktiv alert kanallarına bildiriş göndərilməsi (`notify_manual_scan`) əlavə olundu.
- [x] Telegram yalnız `@` prefiksli username sahəsinə keçirildi (chat ID seçimi çıxarıldı) və birdəfəlik unikal kodlu deep-link (`/api/alerts/telegram/start` + `/verify`) ilə real `/start` təsdiqləmə mərhələsi tətbiq edildi.

---

# Automatic alerts — 8 dekabr 2026

- [x] Bölmənin başlığı altından “Saving…”, “Schedule paused.” və digər rutin əməliyyat mesajlarını sil. Saxlama xətalarını və kanal üzrə test nəticələrini göstər.

# Backend limitləri və kvota sistemi

**Status:** Tamamlandı (7 dekabr 2026).

Frontenddə **Usage & limits** görünüşü (10 şirkət və `şirkət sayı × 3` gündəlik scan limiti placeholder-i) hazırdır, lakin backenddə limitlər və istifadə sayğacı hələ yazılmayıb. Növbəti agent aşağıdakı işləri tamamlamalıdır:

## Backenddə yazılmalı işlər

1. **İstifadə və kvota endpoint-i (`GET /api/usage`):**
   - `main.py` faylında hesabın cari şirkət sayını, şirkət limitini (`10`), bu gün istifadə olunan manual/bulk scan sayını, qalan gündəlik scan haqqını (`şirkət sayı × 3`) və sıfırlanma vaxtını qaytaran endpoint yarat.
2. **Şirkət sayı limitinin yoxlanması (`10` şirkət):**
   - `main.py` daxilindəki `POST /api/companies` və `POST /api/companies/bulk` endpointlərində hesabın mövcud şirkət sayının 10-u keçib-keçmədiyini yoxla və limit dolduqda uyğun HTTP xətası (`403` və ya `429`) qaytar. Bulk əlavə zamanı qismən boş yer qaldıqda necə davranılacağını aydın şəkildə idarə et.
3. **Gündəlik scan sayğacı və limiti (`şirkət sayı × 3`):**
   - `database.py` sxemində hər hesabın gündəlik scan istifadəsini və reset gününü saxlayan cədvəl/sütun əlavə et (UUID açar qaydalarını və Turso/SQLite uyğunluğunu qoru).
   - `main.py` daxilindəki `POST /api/companies/scan-all` və `POST /api/companies/{company_id}/scan` endpointlərində `şirkət sayı × 3` gündəlik limitini yoxla, limit dolduqda blokla və uğurlu/başladılan manual/bulk scanlarda sayğacı artır. `Scan all` zamanı qalan limit bütün şirkətlərə çatmırsa uyğun şəkildə idarə et.
   - `notifications.py` tərəfindən işə salınan avtomatik bildiriş scanlarını (scheduled scans) bu gündəlik scan limitinə **daxil etmə**.
4. **Gündəlik sıfırlanma (reset) qaydası:**
   - Gündəlik scan limitinin hansı vaxt qaydasına görə (məsələn, UTC `00:00`) sıfırlanacağını müəyyən et və tətbiq et.
5. **Mövcud dəyişikliklərdən irəli gələn frontend/backend düzəlişləri:**
   - Yeni `GET /api/usage` və limit qaydalarından sonra mövcud frontend (`frontend/dashboard.js`, `frontend/dashboard.html`, `frontend/dashboard.css`) və backend kodlarında uyğunlaşdırma və ya əlavə düzəliş tələb olunarsa (məsələn, real istifadə olunmuş/qalan scan sayının göstərilməsi, limit dolduqda `Add`/`Scan` düymələrinin və xəta/status mesajlarının yenilənməsi, yaxud mövcud dəyişikliklərdən yaranan hər hansı uyğunsuzluğun aradan qaldırılması), onları da düzəlt.
6. **Yoxlama və hesabat:**
   - `tests/` qovluğunda şirkət limiti, gündəlik scan limiti, avtomatik bildirişlərin limitdən kənar qalması və reset davranışı üçün unit testlər yaz, mövcud bütün testləri (`unittest discover -s tests`) və UI yoxlamalarını işlət.
   - Sonda etdiyin bütün işlər barədə istifadəçiyə ətraflı məlumat ver (README.md və TASKS.md statusunu da yenilə).

## Yoxlama nəticələri

- `database.py` sxeminə UUID xarici açarlı `daily_scan_usage` cədvəli (`account_id`, `usage_date`, `manual_scans`) və `get_usage` / `consume_daily_scan` / `add_company(..., limit=...)` köməkçiləri əlavə edildi; gündəlik sıfırlanma `00:00 UTC` qaydası ilə tətbiq olundu.
- `main.py` faylında `GET /api/usage` yaradıldı; `POST /api/companies` və `POST /api/companies/bulk` üçün 10 şirkət limiti (`403`, bulk zamanı qalan boş yerlər doldurulur), `POST /api/companies/{company_id}/scan` və `POST /api/companies/scan-all` üçün `şirkət sayı × 3` gündəlik scan limiti (`429`) tətbiq edildi. `notifications.py` planlı bildiriş skanları (`queue_alerts=True`) limitdən kənar saxlanıldı.
- `frontend/dashboard.html`, `frontend/dashboard.css` və `frontend/dashboard.js` (`workspace-56`) real `/api/usage` məlumatlarına bağlandı: istifadə olunan/qalan scan sayı, reset vaxtı, işarələnən scan indikatorları və limit dolduqda `Add` / `Choose from database` / `Scan` / `Scan all pages` düymələrinin deaktiv edilməsi əlavə olundu.
- `tests/test_usage_limits.py` əlavə edildi; bütün 32 Python unit testi (`unittest discover -s tests -v`), `node --check frontend/dashboard.js` və izolyasiya olunmuş SQLite üzərində Chromium (1440px və 390px) UI yoxlaması uğurla keçdi.

---

# Automatic alerts və Usage & limits (Frontend & kanal seçimləri)

**Status:** Tamamlandı (7 dekabr 2026).

## Automatic alerts dizaynı

- Dashboarddakı **Automatic alerts** bölməsini yenidən dizayn et. **Companies** bölməsinin başlıq sətrini, sağ tərəfdəki düymə qrupunu, düymə ölçülərini və mobil görünüşdə sətirə keçmə qaydasını nümunə götür.
- Bölmənin öz başlığında yalnız **Automatic alerts** yazısı olsun. Başlıq ikonunu və alt təsviri çıxar. Bölməni tək kart kimi saxla.
- **Send test notification**, **Save settings** və avtomatik cədvəlin açılıb-söndürülməsi görünən yerdə qalsın. Masaüstündə əsas idarələri başlıq sətrində qruplaşdır, mobil ölçüdə təbii şəkildə alt sətrə keçir. Mövcud gözləmə, uğur və xəta mesajlarını saxla.
- Telegram və Gmail üçün daha fərqli kanal seçimi düzəlt. Dairəvi checkbox-lar, hər kanalın adı, seçilmə vəziyyəti və idarəsi eyni sətirdə olan iki yığcam seçim. Kanallar müstəqil açıla bilsin, hər ikisi birgə seçilə bilsin və vəziyyət təkcə rəngdən asılı olmasın. Kanal seçilmədikdə uyğun alıcı sahəsi (Telegram username / Recipient email) disabled olsun. Klaviatura ilə istifadəni və aydın fokus işarəsini yoxla.
- Ümumi **Automatic alerts** (`Scan schedule`) söndürüldükdə və ya izlənilən şirkət olmadıqda bütün forma bölməsi, **Send test notification** və **Save settings** disabled olsun. Sınaq bildirişi seçilmiş kanalları yoxlamalı, cədvəli dəyişməməlidir. **Delivery setup needed** adlı ayrıca blok qaytarılmasın. Quraşdırma üçün vacib olan qısa izah uyğun sahənin yanında qalsın.

## İstifadə limitləri bölməsi və navbar göstəricisi

- **Automatic alerts** bölməsinin altında **Usage & limits** bölməsi yarat. Başlıqda **Automatic alerts not counted toward limits** nişanı göstər, daxilində isə mövcud Whence dizaynına uyğun iki aydın limit kartı istifadə et: **Tracked companies** (proqres barı və qalan/keçilən say qeydi ilə) və **Daily scans per company** (3 günlük scan placeholder göstəricisi ilə).
- Başlanğıc plan üçün **10 izlənən şirkət** həddi göstər. Mövcud şirkətlər siyahısından real sayı hesabla və məsələn, **1 / 10** göstər. Bu say şirkət əlavə və ya silinəndə yenilənsin. 10-dan çox şirkət varsa həqiqi sayı göstər.
- Hər şirkət üçün **gündə 3 scan** qaydası ilə ümumi gündəlik scan limiti **şirkət sayı × 3** olaraq hesablanır (məsələn, 2 şirkət olduqda `6 scans / day`). Avtomatik bildirişlər (scheduled scan) limitə daxil deyil. Bu gün neçə scan edildiyi barədə etibarlı məlumat olmadıqca istifadə sayını, qalan haqqı və sıfırlanma vaxtını göstərmə.
- Navbar-da **Usage & limits** keçidi yalnız ikona və **Usage & limits** sözündən ibarət olsun; sidebar yığılanda (collapsed) loqo və ikonalar yerindən tərpənməsin. Real şirkət sayından istifadə et və keçidi **Usage & limits** bölməsinə bağla. Mobil ekranda əsas naviqasiyanı sıxışdırmayan yerdə saxla. Tam label ekran oxuyucusu üçün əlçatan olsun.
- Bölmədə bir dəfə **Preview · limits are not enforced yet** yaz. Bu mərhələdə yalnız frontend görünüşü hazırlanır. Backend limitləri, kvota sayğacı, sıfırlanma mexanizmi və yeni API yazılmır. Həddə çatanda mövcud **Add** və **Scan** düymələri bloklanmır.

## Tamamlanma yoxlaması

- Masaüstü və mobil görünüşdə **Automatic alerts** bölməsinin Companies ilə uyğunluğunu və navbar-dan limitlərə keçidi yoxla.
- Telegram və Gmail seçimlərini ayrı-ayrılıqda və birlikdə yoxla. Mock edilmiş sınaq bildirişi ilə uğur və xəta mesajlarını təsdiqlə.
- Şirkət sayı yüklənəndə, dəyişəndə və həddi keçəndə göstəricinin real sayı göstərdiyini və əməliyyatların bloklanmadığını yoxla.
- Təqvimdə tarix pəncərəsinin, **Found roles** bölməsinin və scanın tamamlanma axınının işlədiyini saxla.

## Yoxlama nəticələri

- Chromium-da 1440, 390 və 320 px enlərdə başlıq, düymələrin düzülüşü və **Usage** keçidi yoxlanıldı. Telegram və Gmail seçimləri Tab və Space ilə idarə olundu, fokus işarəsi göründü.
- Telegram və Gmail ayrı-ayrılıqda və birlikdə sınaqdan keçirildi. Simulyasiya edilmiş bildirişlərdə uğurlu, qismən uğurlu və xətalı nəticələr göstərildi. Sınaq cədvəli və son planlı scanın nəticəsini dəyişmədi.
- Şirkət sayı əlavə və silmə əməliyyatlarında `0 → 1 → 0` və `10 → 11 → 10` olaraq yeniləndi. 11 şirkətdə **Add** və **Scan** düymələri əlçatan qaldı. Təqvimdə tarix pəncərəsi açıldı və simulyasiya edilmiş scan tamamlananda **Found roles** yenilənib açıldı.
- `node --check frontend/dashboard.js` uğurla tamamlandı. Mövcud Python testlərinin 27-si keçdi.
