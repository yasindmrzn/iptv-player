# KADRAJ

Windows 10/11 için libmpv tabanlı IPTV oynatıcı. Xtream Codes ve M3U/M3U8 destekler.
Uygulama yayın içermez; kendi hesabınızla kullanılır.

## İndir ve kur

1. `KADRAJ-Kurulum.exe` dosyasını indirin: [derlemeler](https://github.com/yasindmrzn/iptv-player/actions/workflows/kadraj-windows.yml?query=branch%3Akadraj+is%3Asuccess)
   sayfasında en üstteki yeşil derlemeyi açın, alttaki **KADRAJ-Kurulum**'a basın ve inen zip'i açın (GitHub girişi gerekir).
2. Çift tıklayın. Windows "Kişisel bilgisayarınızı korudu" derse **Ek bilgi → Yine de çalıştır**.
3. Kurulum bitince program açılır; masaüstüne de simgesi eklenir.

## Geliştirme

```
pip install -r requirements.txt
python main.py                # yanına libmpv-2.dll ve vulkan-1.dll koyun
python tests/smoke.py         # uçtan uca deneme
```

`kadraj` dalına yapılan her gönderimde GitHub Actions uygulamayı Windows'ta dener ve kurulum dosyasını derler.
Kendiliğinden sürüm (Release) yayınlamaz. Elle yayınlarken **Set as the latest release** kutusunu kapatın;
yoksa PashaPlayer'ın `releases/latest` bağlantısı bu dosyaya döner. 1.0.0 kurulum dosyası, Windows gerektirmeyen
`paketleme/tasinabilir.py` ile hazırlandı.

Bu dal, aynı depodaki PashaPlayer'dan bağımsızdır.

## Lisans

GPL-3.0. PyQt6 (GPL v3) ve libmpv/FFmpeg (GPL) içerir; kurulum paketindeki Vulkan yükleyicisi Apache-2.0'dır.
