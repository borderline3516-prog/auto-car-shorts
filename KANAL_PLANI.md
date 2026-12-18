# Gearhead Snapshots — Master Kanal Planı
Son Güncelleme: 18 Aralık 2026
Hedef: Önce 10K–20K düzenli Shorts izlenmesi, ardından 1.000 abone + 8.000 izlenme saati veya 20M Shorts görüntülenmesi (1 Şubat 2027 YPP eşiği).

## 1. Sabit Marka, Görsel Kimlik & Ses Ayarları
- Kanal Adı: Gearhead Snapshots (İngilizce)
- Kanal Ülkesi: Türkiye (AdSense / YPP uyumluluğu)
- Video Dili / Başlık & Açıklama Dili: İngilizce
- Kategori: Arabalar ve Taşıtlar
- Kitle: Çocuklara özel değil (kanal geneli)
- Otomatik Seslendirme: Açık (tercihen manuel yayınlama kontrollü)
- Ses İyileştirme: Test edilecek (egzoz seslerini yumuşatırsa kapatılacak)
- Görsel Stil & Maskot: 2.5D anime otomotiv illüstrasyonu (Initial D tarzı) + kırmızı atkılı beyaz 2D çöp adam maskot
- Ana Anlatıcı Sesi: ElevenLabs — Adam - Dominant, Firm (∞ Infinity / Available forever | voice_id: eGSd0uV8dNQnZuEEX9lu)
  - Not: Eski varsayılan Adam (pNInz6obpgDQGcFmaJgB) 31 Aralık 2026'da kapandığı için kullanılmaz.
- TTS Modeli: Eleven Multilingual v2 (1 kredi/karakter, stability: 0.50, similarity_boost: 0.75)
- Lisans & Bakiye: 60K kredi (ticari kullanım ve Voice Library API erişimi için ücretli plan şarttır)
- SFX / Müzik / Dublaj Kredisi: 0 (yerel assets/sfx1.mp3, sfx2.mp3, bgm.mp3 + YouTube Ses Kitaplığı / telifsiz kaynak)
- Yapay Zeka Bildirimi: Gerçekçi (fotogerçekçi) AI sahne veya AI müzik kullanıldığında Evet (Mayıs 2026 itibarıyla görünür etiket uygulanır)

## 2. İçerik Sütunları (3 Ana Direk)
1. 3'lü Kapışma (35–45 sn Shorts) — Pzt & Cum
   - İlk karede 3'lü split/kolaj kanca (kolaj için 3 adet 16:9 yatay görsel).
   - Üstte bölüm rozeti (1/3 | 2/3 | 3/3).
   - Finalde dev A / B / C yorum kartı.
2. Mekanik "Nasıl Çalışır?" (25–35 sn Shorts) — Çar (ve gerekirse Paz)
   - Otomotiv Teknolojisi / servis gözünden teknik ve özgün yorum.
   - Düz Wikipedia anlatımı yasak; gerçek arıza/bakım mantığı verilir.
3. Hikâye / Drama / Kırılma Anı (35–50 sn Shorts) — Per
   - Paradoks veya şok rakamla açılış.
   - Ortada 1,5–2,5 sn anlatımsız "Listen." ham motor/egzoz molası.
   - JDM / Alman / İtalyan / Amerikan dengesi (aynı marka arka arkaya gelmez).

## 3. Yayın Takvimi ve Saatler (TSİ — YouTube Studio Zamanlanmış)
- 19 Ara 2026 – 9 Oca 2027: Haftada 5 Shorts (Pzt, Çar, Per, Cum, Paz) | Saat: 22:00 TSİ
- 10 Oca 2027+: Haftada 4 Shorts (22:00 TSİ) + 1 Yatay 16:9 (8–10 dk, 23:00 TSİ)
- ABD yaz saati (EDT) geçişinde saatler 1 saat öne çekilir (21:00 / 22:00 TSİ).
- İlk 24 saat yayınlanan videonun başlığı, açıklaması ve kapağı değiştirilmez.
- İlk 1 saatte Discord/WhatsApp dış paylaşımı yapılmaz (soğuk akış verisi temiz okunsun).

## 4. Teknik Altyapı & Üretim Disiplini (GitHub: borderline3516-prog/auto-car-shorts)
- Dosya Yapısı:
  - make_shorts.py (v2 — script_data.json okuyuculu, değişken sahne ağırlıklı, SHA-256 TTS cache, 2–4'lü kolaj, üst rozet, Listen. molası, A/B/C kartı, loudnorm -16 LUFS / -1.5 dBTP)
  - script_data.json (video metni, elevenlabs ayarları, number_map, sahne planı, listen_break, poll)
  - requirements.txt (faster-whisper)
  - .github/workflows/generate_shorts.yml (fonts-dejavu-core, pip + Whisper model cache, .tts_cache, archive: false final_shorts.mp4 çıktısı + 14 gün shorts_assets yedeği)
  - assets/ (görseller + sfx1.mp3, sfx2.mp3, bgm.mp3)
- Gizli Anahtarlar: ELEVENLABS_API_KEY yalnızca GitHub Settings → Secrets and variables → Actions → Secrets altında tutulur (repoya/sohbete yazılmaz).
  - İzinler: Text to Speech (Access) + Voices (read).
- Güvenli Alan (1080x1920): DejaVu Sans, MarginL=60, MarginR=192, sub_margin_v=480, badge_margin_v=305, poll_y=820.
- Kurgu & Politika Kuralları:
  - Minimum 8–10 sahne kesimi (ilk 3 saniyede en az 2 sert geçiş).
  - Sıfır baş/ara ses boşluğu (sadece planlı "Listen." molası hariç).
  - Başka YouTube içerik üreticilerinin kliplerini kırpıp kullanmak yasak (15 Temmuz 2025 özgün olmayan içerik + 1 Ekim 2026 yeniden kullanılan Shorts erişim düşüşü kuralları).
  - ElevenLabs üretimi öncesi senaryo önce Türkçede teknik olarak onaylanır.
  - Metin/ses ayarı değişmeden yapılan tekrar renderlarda .tts_cache sayesinde 0 kredi harcanır (sesi bilinçli yeniden üretmek için stability 0.50 → 0.51 gibi değiştirilir).
  - 60K bütçe limiti: İlk ay ~24.150 kredi (20 Shorts + 1 Uzun + %15 pay).

## 5. Karne ve Geçiş Hedefleri
- Başlangıç Referansı (R34 GT-R, 17 Ara 2026):
  - 7 sa 37 dk: 754 izlenme, %98,8 ort. görüntüleme, %45,3 izlemeye devam
  - 8 sa 48 dk: 855 izlenme, %45,0 izlemeye devam / %55,0 kaydırma
  - ~04:43: 891 izlenme
  - 24. saat kontrolü: 18 Ara 2026, ~19:28 (özellikle Popüler olduğu bölgeler + Kitleyi elde tutma)
- 30 Gün Hedefi:
  - Soğuk Shorts akışında izlemeye devam: %60+
  - Ortalama görüntüleme yüzdesi: %80+ (35–45 sn videoda)
  - 1.000 izlenme başına organik yorum: 10+
  - 10K–20K bandına giren en az 2–3 Short
- Uzun Vadeli Eşik (1 Şub 2027+):
  - Ara hedef: 500 abone + 3.000 izlenme saati veya 3M Shorts (hayran desteği)
  - Ana hedef: 1.000 abone + 8.000 nitelikli izlenme saati (365 gün) veya 20M nitelikli Shorts (90 gün)
  - Aylık Shorts gelir havuzu devamlılığı: Son 90 günde 10M nitelikli Shorts görüntülenmesi (altına düşülürse uzun video geliri etkilenmez)

## 6. Aktif Durum & İlk v2 Lansman
- Depo durumu: v2 altyapı dosyaları GitHub'a yüklendi; ELEVENLABS_API_KEY secret ve script_data.json (eGSd0uV8dNQnZuEEX9lu) bağlantısı tamamlanıyor.
- Sıradaki Video (19 Ara 2026 Cts, 22:00 TSİ): **quattro vs. xDrive vs. 4MATIC**
  - Tahmini maliyet/süre: ~515 karakter (~515 kredi, ~40–44 sn)
  - Görseller: 3 yatay 16:9 kolaj bandı + 8 dikey 9:16 sahne (toplam 11 görsel) + yerel sfx1/sfx2/bgm
