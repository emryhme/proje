# YouTube Klip + Altyazı Aracı

YouTube linki ve zaman damgası listesi ver, araç videoyu indirsin, belirttiğin
aralıkları kessin, otomatik altyazı eklesin (dili kendi algılar) ve seçtiğin
klasöre kaydetsin. Tamamen yerel çalışır — API key gerekmez, ücretsizdir.

## Nasıl Çalışır

1. `ffmpeg` ile video kesme
2. `yt-dlp` ile YouTube'dan indirme
3. `faster-whisper` (yerel, ücretsiz Whisper modeli) ile otomatik altyazı çıkarma
4. `ffmpeg` ile altyazıyı videoya yakma
5. Sonucu senin belirttiğin klasöre kaydetme

## Kurulum

### 1. ffmpeg kurulumu (sistem gereksinimi)

**Windows:**
```
winget install ffmpeg
```
veya https://ffmpeg.org/download.html adresinden indirip PATH'e ekleyin.

**Mac:**
```
brew install ffmpeg
```

**Linux (Ubuntu/Debian):**
```
sudo apt install ffmpeg
```

Kurulumu doğrulamak için terminalde `ffmpeg -version` yazın, bir şeyler
yazdırıyorsa kurulum tamamdır.

### 2. Python paketlerini kurun

```
pip install -r requirements.txt
```

> Not: `faster-whisper` ilk çalıştırmada seçtiğiniz model boyutunu (tiny/base/
> small/medium) otomatik indirir. İnternet bağlantısı gerekir, sadece ilk
> seferde.

### 3. Uygulamayı başlatın

```
python app.py
```

Terminalde çıkan adresi (genelde `http://127.0.0.1:7860`) tarayıcınızda açın.

## Kullanım

1. **YouTube Linki**: İndirmek istediğiniz videonun linkini yapıştırın.
2. **Zaman Damgaları**: Gemini'den (veya başka bir yerden) aldığınız klip
   listesini yapıştırın. Format şu şekilde olmalı — her satırda bir klip:

   ```
   00:02:10 - 00:03:28 Piyasalardaki rotasyon ve yayının önemi
   00:03:29 - 00:05:06 Kriz yönetimi ve erteleme alışkanlığının maliyeti
   ```

3. **Kayıt Klasörü**: Çıktı videolarının kaydedileceği klasör yolu
   (yoksa otomatik oluşturulur).
4. **Model Boyutu**: `tiny`/`base` hızlı ama daha az doğru; `small`/`medium`
   daha yavaş ama daha doğru altyazı üretir. Türkçe içerikte `small` veya
   `medium` önerilir.
5. **"Klipleri Oluştur"** butonuna basın. Sağ tarafta işlem günlüğünü ve
   biten dosyaları göreceksiniz.

Çıktı dosyaları `01_Baslik.mp4`, `02_Baslik.mp4` ... şeklinde sırayla
kaydedilir, isimler klip başlığından otomatik türetilir.

## Sorun Giderme

**"Requested format is not available" / "nsig extraction failed" / "SABR streaming" hatası:**

YouTube sık sık player'ını değiştiriyor, `yt-dlp` da buna karşı sürekli
güncelleniyor. Bu hatayı görürseniz `yt-dlp`'yi güncelleyin:

```
pip install -U yt-dlp
```

Güncelledikten sonra tekrar deneyin. Bu, ayda birkaç kez tekrarlayabilecek
normal bir durumdur — çözüm her zaman güncel `yt-dlp` sürümüdür.

**"Library cublas64_12.dll is not found" / GPU ile ilgili hatalar:**

Bu, sisteminizde CUDA/cuBLAS/cuDNN kütüphaneleri kurulu olmadığında (özellikle
sadece `pip install faster-whisper` yapıp ayrı bir NVIDIA CUDA Toolkit kurulumu
yapılmadığında) ortaya çıkar. Araç bunu otomatik olarak algılayıp CPU'ya
düşecek şekilde ayarlanmıştır — tek seferlik bir uyarı görüp devam edeceksiniz.
Gerçekten GPU hızından faydalanmak isterseniz NVIDIA'nın CUDA Toolkit ve
cuDNN kurulumlarını tamamlamanız gerekir.

## Notlar

- Whisper CPU üzerinde çalışacak şekilde ayarlanmıştır (GPU gerekmez), bu
  yüzden büyük modeller (medium/large) yavaş olabilir. Ciddi hızlanma
  isterseniz `app.py` içindeki `device="cpu"` satırını NVIDIA GPU'nuz varsa
  `device="cuda"` yapabilirsiniz.
- Altyazı stili (font, boyut, konum) `app.py` içindeki `burn_subtitles`
  fonksiyonundaki `style` değişkeninden özelleştirilebilir.
- Şu an altyazılar cümle/segment bazlı yakılıyor (TikTok tarzı kelime kelime
  vurgulu altyazı değil). İsterseniz kelime bazlı stil için `faster-whisper`
  içindeki `word_timestamps=True` seçeneği kullanılarak geliştirilebilir.
"# proje" 
