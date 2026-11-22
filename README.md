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
- Zamanlama: sabit UTC 3 saatlik slotları kullanır. Ana tetikleyici `:17`, aynı slot için ofsetli recovery tetikleyicisi `:47` (01/04/07... UTC) çalışır. Slot anahtarı kullanıldığı için taramanın bitiş süresi bir sonraki 3 saatlik çevrimi kaydıramaz.
- Canlı tarama yalnızca kapanmış **1h, 4h ve 1d** mumlarını kullanır. 15m modülü kaldırıldı; 3 saatlik tarama aralığında geçici 15m olayları tutarlı izleyemiyordu.
- Her çalışmada toplam OHLCV taraması 250 sembolle sınırlıdır: likidite çekirdeği, mevcut ticker verisinden seçilen sınırlı güçlü hareketliler ve kalan evrenden dönüşümlü keşif dilimi birlikte kullanılır.
- Dönüşümlü dilimin sırası saat damgasından değil başarılı tam tarama sayacından ilerler; geciken GitHub çalışmaları belirli coin gruplarını sistematik olarak atlamaz.
- Canlı kalite yenilemesi ticker/spread/likidite verisini günceller; isteğe bağlı 60 sembollük tarihsel kalite örneklemesini atlar. Bu örnekleme manuel kalite workflow'unda bulunur.

## Sinyal mantığı

**Puan eşiği yoktur.** Araştırma raporlarında kalan skorlar yalnızca teşhis/sıralama amaçlıdır; Telegram sinyalini açıp kapatmaz.

1. **Erken giriş:** 1h zamanlamasıyla 4h fiyat yapısı, günlük trend, sıkışma/yükselen dip-tepe ve hacim davranışı birlikte değerlendirilir. Hazırlık koşulları, likidite, yapısal stop ve en az 1.5R hedef alanı uygunsa kırılım öncesinde de doğrudan giriş kartı üretilebilir.
2. **Tetik yakını / retest:** 1h direnç bölgesine yaklaşan veya kırılım sonrası retest yapan yapı, 4h/günlük bağlam, göreceli güç, spread ve stop koşullarıyla birlikte değerlendirilir.
3. **Teyitli kırılım:** En yeni 4 kapanmış 1h mum içinde önceki direncin geçerli kırılımı aranır; kırılım mumunda en az 1.5x göreceli hacim ve pozitif getiri, ayrıca BTC'ye karşı pozitif 4h göreceli güç aranır. Güncel fiyatın kırılım alanını tutması gerekir. Ayrıca spread, kalite ve yapısal geçersizlik seviyesi kontrol edilir.

- Telegram tarama başına en fazla 3 yeni kart gönderir; teyitli kırılımlar önceliklidir.
- Aynı aşama tekrar tekrar gönderilmez. Erken izleme sonrasında teyitli kırılıma geçiş, 24 saatlik tekrar süresini aşabilir; böylece önemli teyit bildirimi kaybolmaz.
- Düşük güvenli birikim gözlemleri raporda kalır; ancak sıkı hazırlık + giriş konumu + stop + hedef/RR koşulları sağlanırsa "erken giriş" kartı gönderilir. Kart otomatik emir değildir.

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
- Regresyon testleri: kod/config/test dosyaları değiştiğinde.

Veri kontrolü, tam tarihsel kalite örneklemesi, manuel teknik tarama/backtest ve evren keşfi workflow'ları yalnızca elle başlatılır. Canlı tarama her seferinde test paketi, ileri sonuç ölçümü veya tarihsel backtest çalıştırmaz.

Actions dakikalarının kesin hesabı GitHub faturalandırma ekranından kontrol edilmelidir. Son 30 günlük eski canlı workflow kayıtlarında başarılı koşuların ortanca süresi yaklaşık 6.27 dakika, p90 süresi 7.37 dakikaydı. 3 saatlik düzende ayda yaklaşık 240 canlı çalışma olur; eski p90 süresiyle yapılan kaba projeksiyon yaklaşık 1.768 dakikadır (haftada iki kez yapılan performans işi buna eklenir). Yeni akışta 15m OHLCV, canlı test adımı, 60 sembollük opsiyonel geçmiş örneklemesi ve her taramadaki outcome fetch'i kaldırıldığı için gerçek süre daha kısa olmalıdır. Bu bir tahmindir, kota garantisi değildir.

## Performans ve sınırlamalar

- İleri sonuç ölçümü yalnızca 1d/3d/7d/14d/30d ufukları olgunlaştığında veri ister; aynı sembol için tek OHLCV isteğini paylaşır ve tamamlanmış ufukları tekrar çekmez.
- Canlı algoritmanın tamamını geçmişte aynı evren ve aynı zaman damgasıyla yeniden oynatan noktasal backtest henüz tamamlanmadı. Mevcut basit 1h backtest, canlı aşama mantığının doğrulaması değildir.
- 3 saatlik tarama kısa ömürlü hareketleri kaçırabilir. Bu, kota sınırını korumak için kabul edilen bir değiş tokuştur.
- Dönüşümlü evren geniş coin kapsaması sağlar; ayrıca mevcut ticker verisindeki güçlü 24s hareketliler, ek OHLCV çağrısı artırmadan sınırlı bir öncelik kontenjanına alınır. Yalnızca OKX/Gate.io kapsamındaki ve yeterli veri kalitesindeki pariteler analiz edilebilir.
- Fibonacci, Parabolic SAR ve Libra heuristikleri ana analiz hattından çıkarılmıştır. Mum yapıları ve klasik OBO/TOBO pivot değerlendirmeleri yalnızca destekleyici kanıttır; tek başına giriş tetiklemez.
- `reports/early_radar_mover_audit.csv` mevcut ticker verisinden, 24s değişimi en az %10 veya 24s dipten toparlanması en az %8 olan coinleri gösterir. OHLCV bütçesine girmeyenler ve taranıp teyit alamayanlar ayrı işaretlenir; ek API çağrısı oluşturmaz.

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
