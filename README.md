# JARVIS (Windows)

Gerçek zamanlı sesli yapay zeka asistanı — Gemini tabanlı, Windows için.

## Kurulum
1. `setup.bat` dosyasına çift tıkla. Uygun bir Python (3.11-3.13) yoksa kendisi JARVIS klasörüne kurar; başka Python'lara dokunmaz, yönetici izni gerekmez.
2. `run.bat` ile başlat; ilk açılışta Gemini API anahtarını gir (https://aistudio.google.com/apikey).

Yönetici yetkisiyle başlatmak için `run_admin.bat`.

## Güncelleme
Program açılışta yeni sürümü kontrol eder ve sorarak günceller. Ayarların (`config/api_keys.json`) ve hafızan (`memory/*.json`) korunur.

## Hafıza ve gizlilik
Konuşmalar yalnızca bu bilgisayarda `memory/conversations.jsonl` ve `memory/episodes.json` dosyalarına kaydedilir; hiçbir yere gönderilmez (özetleme için metin, kullanıcının kendi Gemini anahtarıyla Google API'sine gider). JARVIS'e "konuşma geçmişimi sil" diyerek veya bu dosyaları silerek temizleyebilirsiniz.
