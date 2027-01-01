# Spot Early Radar

OKX ve Gate.io kamu spot verisi üzerinde, yükseliş başlamadan önce oluşan birikim/sıkışma yapılarını ve kapanmış mumlarla teyit edilen kırılımları araştıran, salt-okunur bir kripto radar sistemi.

## Kapsam ve güvenlik

- Yalnızca spot kripto pariteleri; vadeli işlemler, kaldıraç ve emir gönderimi yok.
- Ana kaynak OKX, ek kaynak Gate.io'dur; borsaya işlem API anahtarı gönderilmez.
- Telegram bildirimleri araştırma/izleme amaçlıdır; otomatik alım-satım talimatı değildir.
- Tokenize hisse/ETF ve emtia ürünleri kripto evreninden çıkarılır. MEXC'nin `ON` uzantılı hisse-wrapper ailesi varsayılan olarak engellenir; bilinen gerçek kripto sembolleri için açık istisnalar vardır.
- Temel veri, haber, token kilit açılımı, holder yoğunluğu ve on-chain akış entegrasyonu henüz yoktur. Eksik veri pozitif kanıt sayılmaz.

## Canlı tarama düzeni

- Workflow: `.github/workflows/spot-early-radar-live.yml`
- Zamanlama: ana tarama UTC saatlerinde `:17` dakikasında her 3 saatte bir çalışır. Ek kurtarma kontrolü her saat `:47` dakikasında çalışır; kayıtlı 3 saatlik slot anahtarı sayesinde aynı slotta başarılı tarama varsa tekrar tam tarama yapılmaz. Böylece geciken/başarısız tetikleyici için saatlik kurtarma şansı vardır.
- Zamanlanmış taramalar Telegram mesajı göndermez. Telegram entegrasyonu korunur; bildirim veya test mesajı yalnızca manuel workflow çalıştırmasında ilgili seçenek açıkça seçilirse gönderilir.
- Canlı tarama yalnızca kapanmış **1h, 4h ve 1d** mumlarını kullanır. 15m modülü kaldırıldı; 3 saatlik tarama aralığında geçici 15m olayları tutarlı izleyemiyordu.
- Her çalışmada toplam OHLCV taraması 250 sembolle sınırlıdır: likidite çekirdeği, mevcut ticker verisinden seçilen sınırlı güçlü hareketliler ve kalan evrenden dönüşümlü keşif dilimi birlikte kullanılır.
- Dönüşümlü dilimin sırası saat damgasından değil başarılı tam tarama sayacından ilerler; geciken GitHub çalışmaları belirli coin gruplarını sistematik olarak atlamaz.
- Canlı kalite yenilemesi ticker/spread/likidite verisini günceller; isteğe bağlı 60 sembollük tarihsel kalite örneklemesini atlar. Bu örnekleme manuel kalite workflow'unda bulunur.

## Sinyal mantığı

**Puan eşiği yoktur.** Araştırma raporlarında kalan skorlar yalnızca teşhis/sıralama amaçlıdır; Telegram sinyalini açıp kapatmaz.

1. **Giriş bölgesi:** Radar erken hazırlığı kendi içinde izler; Telegram'a erken izleme kartı göndermez. 4h onaylı dip/tepe yapısı, günlük bağlam, göreceli güç, hacim/OBV, spread, yapısal stop ve en az 1.5R hedef alanı birlikte uygun olduğunda, fiyat direnç tetik/retest bölgesine geldiğinde tek işlem kartı üretir.
2. **Tetik yakını / retest:** 1h direnç bölgesine yaklaşan veya kırılım sonrası retest yapan yapı, 4h/günlük bağlam, göreceli güç, spread ve stop koşullarıyla birlikte değerlendirilir.
3. **Teyitli kırılım:** En yeni 4 kapanmış 1h mum içinde önceki direncin geçerli kırılımı aranır; kırılım mumunda en az 1.5x göreceli hacim ve pozitif getiri, ayrıca BTC'ye karşı pozitif 4h göreceli güç aranır. Güncel fiyatın kırılım alanını tutması gerekir. Ayrıca spread, kalite ve yapısal geçersizlik seviyesi kontrol edilir.

- Telegram tarama başına en fazla 3 yeni işlem kartı gönderir; en güçlü giriş konumu, göreceli güç, R/R ve hacim/likidite kalitesi birlikte sıralamada kullanılır.
- Aynı coin aynı aktif kurulum boyunca yalnızca bir kez bildirilir. Erken giriş / tetik / teyit aşamalarının değişmesi ikinci bir Telegram kartı oluşturmaz; tekrar süresi 24 saattir.
- Erken izleme, birikim ve hazırlık radarın kendi raporunda kalır. Telegram kartı yalnızca direnç tetik/retest bölgesinde veya uzamamış geçerli kırılımda işlem koşulları tamamlandığında gönderilir. Kart otomatik emir değildir.

## TP ve risk referansları

- **TP1:** Fiyatın önündeki en yakın desteklenen yapısal direnç hedefidir; %5, %10 veya başka bir mesafede olabilir. Geçerli teyitli kırılımda yapısal direnç yoksa açıkça etiketlenmiş ATR/risk tabanlı fallback kullanılabilir. Sabit %20 tabanı yoktur.
- **TP2/TP3:** Sonraki ayrı yapısal seviyelerdir. Yeterli direnç verisi yoksa hedef uydurulmaz.
- %20 ve üzeri yapısal alan bulunup bulunmadığı ayrıca raporlanır; sinyal şartı değildir.
- Stop/geçersizlik seviyesi yapısal destek ve ATR tamponuyla hesaplanır. Spread ve yapısal stop riski Telegram uygunluğunda kontrol edilir.
- Hedefler senaryodur; başarı olasılığı veya garanti edilmiş getiri değildir.

## GitHub Actions ve kota

Otomatik zamanlanmış işler:
- Canlı tarama: her 3 saatte bir.
- Performans/ileri sonuç ölçümü: haftada iki kez (`01:17 UTC, Pazartesi ve Perşembe`).
- Kaçırılan-hareket denetimi: her gün `01:37 UTC`; son likit yükselişleri ve toparlanmaları iki borsada geriye dönük inceler, Telegram göndermez.
- Regresyon testleri: kod/config/test dosyaları değiştiğinde.

Veri kontrolü, tam tarihsel kalite örneklemesi, manuel teknik tarama/backtest ve evren keşfi workflow'ları yalnızca elle başlatılır. Canlı tarama her seferinde test paketi, ileri sonuç ölçümü veya tarihsel backtest çalıştırmaz.

Actions dakikalarının kesin hesabı GitHub faturalandırma ekranından kontrol edilmelidir. Son 30 günlük eski canlı workflow kayıtlarında başarılı koşuların ortanca süresi yaklaşık 6.27 dakika, p90 süresi 7.37 dakikaydı. 3 saatlik düzende ayda yaklaşık 240 canlı çalışma olur; eski p90 süresiyle yapılan kaba projeksiyon yaklaşık 1.768 dakikadır (haftada iki kez yapılan performans işi buna eklenir). Yeni akışta 15m OHLCV, canlı test adımı, 60 sembollük opsiyonel geçmiş örneklemesi ve her taramadaki outcome fetch'i kaldırıldığı için gerçek süre daha kısa olmalıdır. Bu bir tahmindir, kota garantisi değildir.

## Performans ve sınırlamalar

- Tarihsel referans workflow'u ayda bir (veya manuel) çalışır; mevcut borsanın erişilebilir 1h verisiyle 1095 güne kadar, ilk aşamada en likit 15 sembolü değerlendirir. Bu ayrı bir basit momentum benchmark'ıdır; canlı çok-zaman-dilimli tarayıcının geriye dönük doğrulaması değildir ve mevcut coin evreniyle sınırlı olduğu için delist olmuş coinleri kapsamaz.
- İleri sonuç ölçümü yalnızca 1d/3d/7d/14d/30d ufukları olgunlaştığında veri ister; aynı sembol için tek OHLCV isteğini paylaşır ve tamamlanmış ufukları tekrar çekmez.
- Canlı algoritmanın tamamını geçmişte aynı evren ve aynı zaman damgasıyla yeniden oynatan noktasal backtest henüz tamamlanmadı. Mevcut basit 1h backtest, canlı aşama mantığının doğrulaması değildir.
- 3 saatlik tarama kısa ömürlü hareketleri kaçırabilir. Bu, kota sınırını korumak için kabul edilen bir değiş tokuştur.
- Dönüşümlü evren geniş coin kapsaması sağlar; ayrıca mevcut ticker verisindeki güçlü 24s hareketliler, ek OHLCV çağrısı artırmadan sınırlı bir öncelik kontenjanına alınır. Yalnızca OKX/Gate.io kapsamındaki ve yeterli veri kalitesindeki pariteler analiz edilebilir.
- Fibonacci, Parabolic SAR ve Libra heuristikleri ana analiz hattından çıkarılmıştır. Yükselen dip/tepe dizileri kapanmış mumlarda onaylanmış yerel pivotlardan çıkarılır; 4h ana yapı, günlük daha geniş teyit, 1h ise giriş zamanlamasıdır. OBO/TOBO etiketleri 4h/günlükte yalnızca açıklayıcı bağlamdır; mevcut geometrik tespit tek başına puan eklemez, sinyal üretmez veya veto uygulamaz. Asıl ağırlık gerçek pivot dizisi, direnç davranışı, hacim/OBV ve risk koşullarındadır.
- Haftalık/aylık bağlam aynı günlük mumlardan türetilir; tamamlanmamış mevcut hafta/ay mumları trend hesabına katılmaz. Ek borsa isteği oluşturulmaz.
- `reports/early_radar_mover_audit.csv` mevcut ticker verisinden, 24s değişimi en az %10 veya 24s dipten toparlanması en az %8 olan coinleri gösterir. OHLCV bütçesine girmeyenler ve taranıp teyit alamayanlar ayrı işaretlenir; ek API çağrısı oluşturmaz.

## Erken keşif EMA araştırma katmanı

Canlı tarama raporu, yalnızca kapanmış mumlardan hesaplanan araştırma amaçlı EMA kanıtlarını ayrıca kaydeder:
- 1h EMA 5/9/13
- 4h EMA 13/21/34
- Günlük EMA 9/21/50
- Günlük EMA50/EMA200 gerçek yukarı kesişimi (yalnızca kesişim anında Golden Cross olarak işaretlenir).

Bu kanıtlar erken keşif/watchlist puanına eklenir; işlem uygunluğu, giriş/stop/TP, Telegram ve emir yürütme koşullarını değiştirmez. EMA hizalanması başarı olasılığı değildir. Sonraki günlerin ileri sonuçları, mevcut performans ölçümünden ayrı etiketlenmeli ve önceki dönemlerle aynı yöntem kullanılarak karşılaştırılmalıdır. `scripts/early_discovery_outcome_tracker.py`, ilk görülen EMA destekli erken keşifleri EMA desteği olmayan erken keşif gözlemlerinden ayrı takip eder; 24 saat, 72 saat ve 7 günlük ilk-seen fiyat getirilerini raporlar. Bunlar ücret/kayma içermeyen fiyat gözlemleridir, gerçekleşmiş PnL değildir. Durum `config/early_discovery_outcomes.json` içinde korunur ve rapor/artifact olarak yüklenir.

## İlgili dosyalar

- Canlı workflow: `.github/workflows/spot-early-radar-live.yml`
- Performans workflow: `.github/workflows/spot-early-radar-performance.yml`
- Test workflow: `.github/workflows/spot-early-radar-tests.yml`
- Sinyal kuralları: `config/early_radar_rules.json`
- Ortak sembol filtresi ve rotasyon: `scripts/market_universe.py`
- Tarayıcı: `scripts/early_radar_scan.py`
- Telegram: `scripts/telegram_notify.py`
- Canlı kaçırılan-hareket denetimi: `reports/early_radar_mover_audit.csv`
- Manuel tarihsel kaçırılan-hareket replay'i: `scripts/missed_mover_diagnostic.py`
- İleri sonuç takibi: `scripts/alert_outcome_tracker.py`
- Canlı kurulum ve Telegram: [docs/telegram-live-monitor-setup.md](docs/telegram-live-monitor-setup.md)
