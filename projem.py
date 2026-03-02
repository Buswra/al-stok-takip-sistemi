"""
AI Destekli Stok Takip Uygulaması
Gereksinimler: pip install PyQt6 matplotlib numpy
"""

import sys
import sqlite3
import json
import math
from datetime import datetime, timedelta
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QTableWidget, QTableWidgetItem, QDialog,
    QFormLayout, QLineEdit, QSpinBox, QDoubleSpinBox, QMessageBox,
    QHeaderView, QFrame, QScrollArea, QTextEdit, QTabWidget,
    QProgressBar, QComboBox, QSplitter, QGroupBox
)
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal, QPropertyAnimation, QEasingCurve
from PyQt6.QtGui import QFont, QColor, QPalette, QIcon, QPainter, QLinearGradient, QBrush, QPen
import matplotlib
matplotlib.use('Qt5Agg')
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import numpy as np


# ─── VERİTABANI YÖNETİMİ ────────────────────────────────────────────────────

class Database:
    MAX_URUN = 50

    def __init__(self):
        self.conn = sqlite3.connect("stok.db")
        self.conn.row_factory = sqlite3.Row
        self._tablo_olustur()

    def _tablo_olustur(self):
        c = self.conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS urunler (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ad TEXT NOT NULL,
                kategori TEXT DEFAULT 'Genel',
                stok INTEGER DEFAULT 0,
                min_stok INTEGER DEFAULT 5,
                max_stok INTEGER DEFAULT 100,
                fiyat REAL DEFAULT 0.0,
                birim TEXT DEFAULT 'Adet',
                olusturma_tarihi TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS hareketler (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                urun_id INTEGER,
                tip TEXT,
                miktar INTEGER,
                tarih TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(urun_id) REFERENCES urunler(id)
            )
        """)
        self.conn.commit()

    def urun_sayisi(self):
        return self.conn.execute("SELECT COUNT(*) FROM urunler").fetchone()[0]

    def urun_ekle(self, ad, kategori, stok, min_stok, max_stok, fiyat, birim):
        if self.urun_sayisi() >= self.MAX_URUN:
            raise Exception(f"Maksimum {self.MAX_URUN} ürün eklenebilir!")
        c = self.conn.cursor()
        c.execute("""
            INSERT INTO urunler (ad, kategori, stok, min_stok, max_stok, fiyat, birim)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (ad, kategori, stok, min_stok, max_stok, fiyat, birim))
        self.conn.commit()
        self._hareket_ekle(c.lastrowid, "GİRİŞ", stok)
        return c.lastrowid

    def urun_guncelle(self, uid, ad, kategori, stok, min_stok, max_stok, fiyat, birim):
        eski = self.urun_getir(uid)
        self.conn.execute("""
            UPDATE urunler SET ad=?, kategori=?, stok=?, min_stok=?, max_stok=?, fiyat=?, birim=?
            WHERE id=?
        """, (ad, kategori, stok, min_stok, max_stok, fiyat, birim, uid))
        self.conn.commit()
        fark = stok - eski['stok']
        if fark != 0:
            self._hareket_ekle(uid, "GİRİŞ" if fark > 0 else "ÇIKIŞ", abs(fark))

    def urun_sil(self, uid):
        self.conn.execute("DELETE FROM hareketler WHERE urun_id=?", (uid,))
        self.conn.execute("DELETE FROM urunler WHERE id=?", (uid,))
        self.conn.commit()

    def urun_getir(self, uid):
        return self.conn.execute("SELECT * FROM urunler WHERE id=?", (uid,)).fetchone()

    def tum_urunler(self):
        return self.conn.execute("SELECT * FROM urunler ORDER BY ad").fetchall()

    def _hareket_ekle(self, urun_id, tip, miktar):
        self.conn.execute("""
            INSERT INTO hareketler (urun_id, tip, miktar) VALUES (?, ?, ?)
        """, (urun_id, tip, miktar))
        self.conn.commit()

    def hareketler_getir(self, urun_id, limit=30):
        return self.conn.execute("""
            SELECT * FROM hareketler WHERE urun_id=? ORDER BY tarih DESC LIMIT ?
        """, (urun_id, limit)).fetchall()

    def kritik_urunler(self):
        return self.conn.execute("""
            SELECT * FROM urunler WHERE stok <= min_stok ORDER BY (stok * 1.0 / min_stok) ASC
        """).fetchall()

    def kategori_istatistik(self):
        return self.conn.execute("""
            SELECT kategori, COUNT(*) as sayi, SUM(stok) as toplam_stok, SUM(stok*fiyat) as toplam_deger
            FROM urunler GROUP BY kategori
        """).fetchall()


# ─── AI MOTORİ ───────────────────────────────────────────────────────────────

class AIMotor:
    """Basit kural tabanlı + istatistiksel AI stok tahmini"""

    def stok_analiz(self, urun, hareketler):
        sonuclar = {
            "durum": "",
            "renk": "",
            "uyarilar": [],
            "tavsiye": "",
            "tahmin_gun": 0,
            "risk_skoru": 0
        }

        stok = urun['stok']
        min_s = urun['min_stok']
        max_s = urun['max_stok']
        doluluk = stok / max_s if max_s > 0 else 0

        # Risk skoru hesapla (0-100)
        risk = 0
        if stok == 0:
            risk = 100
        elif stok <= min_s:
            risk = 80
        elif stok <= min_s * 1.5:
            risk = 60
        elif stok >= max_s * 0.95:
            risk = 30  # Fazla stok da risk
        else:
            risk = max(0, 20 - int(doluluk * 20))

        sonuclar["risk_skoru"] = risk

        # Durum belirleme
        if stok == 0:
            sonuclar["durum"] = "🔴 KRİTİK - TÜKENDİ"
            sonuclar["renk"] = "#FF4444"
            sonuclar["uyarilar"].append("⚠️ Stok tamamen bitti! Acil sipariş gerekli.")
        elif stok <= min_s:
            sonuclar["durum"] = "🟠 DÜŞÜk STOK"
            sonuclar["renk"] = "#FF8C00"
            sonuclar["uyarilar"].append(f"⚠️ Stok kritik seviyenin ({min_s}) altında!")
        elif stok >= max_s * 0.95:
            sonuclar["durum"] = "🟡 DOLU"
            sonuclar["renk"] = "#FFD700"
            sonuclar["uyarilar"].append("📦 Depo kapasitesi dolmak üzere.")
        else:
            sonuclar["durum"] = "🟢 NORMAL"
            sonuclar["renk"] = "#00C851"

        # Hareket analizi
        if hareketler:
            cikis_miktarlari = [h['miktar'] for h in hareketler if h['tip'] == 'ÇIKIŞ']
            if cikis_miktarlari:
                ort_gunluk = sum(cikis_miktarlari) / max(len(cikis_miktarlari), 1)
                if ort_gunluk > 0:
                    kalan_gun = int(stok / ort_gunluk)
                    sonuclar["tahmin_gun"] = kalan_gun
                    if kalan_gun <= 7:
                        sonuclar["uyarilar"].append(f"📅 Bu hızda ~{kalan_gun} gün içinde bitecek!")
                    elif kalan_gun <= 14:
                        sonuclar["uyarilar"].append(f"📅 Yaklaşık {kalan_gun} gün yeterli stok var.")

        # Tavsiye üret
        if risk >= 80:
            miktar = max_s - stok
            sonuclar["tavsiye"] = f"🛒 ACİL: En az {miktar} adet sipariş verilmeli!"
        elif risk >= 60:
            miktar = max_s - stok
            sonuclar["tavsiye"] = f"🛒 Yakında {miktar} adet sipariş planlanmalı."
        elif risk >= 30 and stok >= max_s * 0.95:
            sonuclar["tavsiye"] = "⏸️ Stok fazla, yeni sipariş beklemeyin."
        else:
            sonuclar["tavsiye"] = "✅ Stok durumu sağlıklı, takip etmeye devam edin."

        return sonuclar

    def genel_rapor(self, urunler, db):
        """Tüm stok için genel AI raporu"""
        kritik = [u for u in urunler if u['stok'] <= u['min_stok']]
        dolu = [u for u in urunler if u['stok'] >= u['max_stok'] * 0.95]
        toplam_deger = sum(u['stok'] * u['fiyat'] for u in urunler)

        rapor = f"""
╔══════════════════════════════════════╗
║       🤖 AI STOK ANALİZ RAPORU       ║
╚══════════════════════════════════════╝

📊 GENEL DURUM
─────────────────────────────────────
• Toplam Ürün: {len(urunler)}/{db.MAX_URUN}
• Kritik Stok: {len(kritik)} ürün
• Dolu Depo: {len(dolu)} ürün
• Toplam Stok Değeri: {toplam_deger:,.2f} ₺

🔴 KRİTİK UYARILAR
─────────────────────────────────────"""

        if kritik:
            for u in kritik[:5]:
                rapor += f"\n• {u['ad']}: {u['stok']} adet (Min: {u['min_stok']})"
        else:
            rapor += "\n• Kritik ürün yok ✅"

        rapor += f"""

🟡 TAVSİYELER
─────────────────────────────────────"""

        if len(kritik) > 0:
            rapor += f"\n• {len(kritik)} ürün için acilen sipariş açın."
        if len(dolu) > 0:
            rapor += f"\n• {len(dolu)} ürünün siparişini durdurun."
        if len(urunler) < 10:
            rapor += "\n• Ürün portföyünüzü genişletmeyi düşünün."
        if len(kritik) == 0 and len(dolu) == 0:
            rapor += "\n• Stok durumu genel olarak iyi görünüyor! 🎉"

        rapor += f"""

⏱️ Rapor Tarihi: {datetime.now().strftime('%d/%m/%Y %H:%M')}
"""
        return rapor


# ─── ÜRÜN FORM DİYALOĞU ──────────────────────────────────────────────────────

class UrunForm(QDialog):
    KATEGORILER = ["Genel", "Elektronik", "Gıda", "Tekstil", "Kozmetik", "Kırtasiye", "Diğer"]
    BİRİMLER = ["Adet", "Kg", "Lt", "Metre", "Kutu", "Paket"]

    def __init__(self, parent=None, urun=None):
        super().__init__(parent)
        self.urun = urun
        self.setWindowTitle("Ürün Ekle" if not urun else "Ürün Düzenle")
        self.setFixedSize(420, 480)
        self.setStyleSheet("""
            QDialog { background: #1E1E2E; color: #CDD6F4; }
            QLabel { color: #CDD6F4; font-size: 13px; }
            QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
                background: #313244; color: #CDD6F4; border: 1px solid #45475A;
                border-radius: 6px; padding: 6px 10px; font-size: 13px;
            }
            QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
                border: 1px solid #89B4FA;
            }
            QPushButton {
                background: #89B4FA; color: #1E1E2E; border: none;
                border-radius: 8px; padding: 10px; font-size: 13px; font-weight: bold;
            }
            QPushButton:hover { background: #B4BEFE; }
            QPushButton#iptal { background: #45475A; color: #CDD6F4; }
            QPushButton#iptal:hover { background: #585B70; }
        """)
        self._ui_olustur()
        if urun:
            self._doldur()

    def _ui_olustur(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 20, 20, 20)

        baslik = QLabel("📦 " + ("Ürün Düzenle" if self.urun else "Yeni Ürün Ekle"))
        baslik.setStyleSheet("font-size: 16px; font-weight: bold; color: #89B4FA; margin-bottom: 8px;")
        layout.addWidget(baslik)

        form = QFormLayout()
        form.setSpacing(10)

        self.ad_input = QLineEdit()
        self.ad_input.setPlaceholderText("Ürün adı...")
        form.addRow("Ürün Adı:", self.ad_input)

        self.kategori_input = QComboBox()
        self.kategori_input.addItems(self.KATEGORILER)
        form.addRow("Kategori:", self.kategori_input)

        self.stok_input = QSpinBox()
        self.stok_input.setRange(0, 99999)
        form.addRow("Mevcut Stok:", self.stok_input)

        self.min_input = QSpinBox()
        self.min_input.setRange(0, 9999)
        self.min_input.setValue(5)
        form.addRow("Minimum Stok:", self.min_input)

        self.max_input = QSpinBox()
        self.max_input.setRange(1, 99999)
        self.max_input.setValue(100)
        form.addRow("Maksimum Stok:", self.max_input)

        self.fiyat_input = QDoubleSpinBox()
        self.fiyat_input.setRange(0, 9999999)
        self.fiyat_input.setDecimals(2)
        self.fiyat_input.setSuffix(" ₺")
        form.addRow("Birim Fiyat:", self.fiyat_input)

        self.birim_input = QComboBox()
        self.birim_input.addItems(self.BİRİMLER)
        form.addRow("Birim:", self.birim_input)

        layout.addLayout(form)
        layout.addStretch()

        buton_layout = QHBoxLayout()
        iptal_btn = QPushButton("İptal")
        iptal_btn.setObjectName("iptal")
        iptal_btn.clicked.connect(self.reject)

        kaydet_btn = QPushButton("💾 Kaydet")
        kaydet_btn.clicked.connect(self._kaydet)

        buton_layout.addWidget(iptal_btn)
        buton_layout.addWidget(kaydet_btn)
        layout.addLayout(buton_layout)

    def _doldur(self):
        u = self.urun
        self.ad_input.setText(u['ad'])
        idx = self.kategori_input.findText(u['kategori'])
        if idx >= 0: self.kategori_input.setCurrentIndex(idx)
        self.stok_input.setValue(u['stok'])
        self.min_input.setValue(u['min_stok'])
        self.max_input.setValue(u['max_stok'])
        self.fiyat_input.setValue(u['fiyat'])
        birim_idx = self.birim_input.findText(u['birim'])
        if birim_idx >= 0: self.birim_input.setCurrentIndex(birim_idx)

    def _kaydet(self):
        if not self.ad_input.text().strip():
            QMessageBox.warning(self, "Hata", "Ürün adı boş olamaz!")
            return
        if self.min_input.value() >= self.max_input.value():
            QMessageBox.warning(self, "Hata", "Minimum stok, maksimumdan küçük olmalı!")
            return
        self.accept()

    def veri(self):
        return {
            "ad": self.ad_input.text().strip(),
            "kategori": self.kategori_input.currentText(),
            "stok": self.stok_input.value(),
            "min_stok": self.min_input.value(),
            "max_stok": self.max_input.value(),
            "fiyat": self.fiyat_input.value(),
            "birim": self.birim_input.currentText()
        }


# ─── GRAFİK BİLEŞENİ ─────────────────────────────────────────────────────────

class StokGrafik(FigureCanvas):
    def __init__(self):
        self.fig = Figure(figsize=(6, 3.5), facecolor='#1E1E2E')
        super().__init__(self.fig)
        self.setStyleSheet("background: #1E1E2E; border-radius: 8px;")

    def guncelle(self, urunler):
        self.fig.clear()
        if not urunler:
            return

        ax = self.fig.add_subplot(111, facecolor='#1E1E2E')
        adlar = [u['ad'][:12] + ('…' if len(u['ad']) > 12 else '') for u in urunler[:15]]
        stoklar = [u['stok'] for u in urunler[:15]]
        max_stoklar = [u['max_stok'] for u in urunler[:15]]
        min_stoklar = [u['min_stok'] for u in urunler[:15]]

        x = np.arange(len(adlar))
        renkler = []
        for u in urunler[:15]:
            if u['stok'] <= u['min_stok']:
                renkler.append('#FF6B6B')
            elif u['stok'] >= u['max_stok'] * 0.9:
                renkler.append('#FFD93D')
            else:
                renkler.append('#6BCB77')

        bars = ax.bar(x, stoklar, color=renkler, alpha=0.85, width=0.6, zorder=3)
        ax.plot(x, min_stoklar, 'o--', color='#FF8C00', linewidth=1.5,
                markersize=4, label='Min Stok', zorder=4)
        ax.plot(x, max_stoklar, 's--', color='#89B4FA', linewidth=1.5,
                markersize=4, label='Maks Stok', zorder=4)

        ax.set_xticks(x)
        ax.set_xticklabels(adlar, rotation=30, ha='right', color='#CDD6F4', fontsize=8)
        ax.tick_params(colors='#CDD6F4', labelsize=8)
        ax.spines[:].set_color('#45475A')
        ax.set_facecolor('#1E1E2E')
        ax.grid(axis='y', color='#313244', linewidth=0.5, zorder=0)
        ax.legend(facecolor='#313244', edgecolor='#45475A', labelcolor='#CDD6F4', fontsize=8)
        ax.set_title('Ürün Stok Durumu', color='#89B4FA', fontsize=11, pad=10)

        for bar, val in zip(bars, stoklar):
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.5,
                    str(val), ha='center', va='bottom', color='#CDD6F4', fontsize=7)

        self.fig.tight_layout()
        self.draw()


# ─── ANA PENCERE ─────────────────────────────────────────────────────────────

class AnaPencere(QMainWindow):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.ai = AIMotor()
        self.setWindowTitle("🤖 AI Stok Takip Sistemi")
        self.setMinimumSize(1100, 750)
        self._stil_uygula()
        self._ui_olustur()
        self._verileri_yukle()

        # Otomatik yenileme (30 sn)
        self.timer = QTimer()
        self.timer.timeout.connect(self._verileri_yukle)
        self.timer.start(30000)

    def _stil_uygula(self):
        self.setStyleSheet("""
            QMainWindow { background: #1E1E2E; }
            QWidget { background: #1E1E2E; color: #CDD6F4; font-family: 'Segoe UI', Arial; }
            QTableWidget {
                background: #181825; color: #CDD6F4;
                gridline-color: #313244; border: 1px solid #313244;
                border-radius: 8px; font-size: 12px;
            }
            QTableWidget::item { padding: 8px; border-bottom: 1px solid #252535; }
            QTableWidget::item:selected { background: #313244; color: #89B4FA; }
            QHeaderView::section {
                background: #313244; color: #89B4FA;
                padding: 10px; border: none; font-weight: bold; font-size: 12px;
            }
            QPushButton {
                background: #313244; color: #CDD6F4; border: 1px solid #45475A;
                border-radius: 8px; padding: 8px 16px; font-size: 12px;
            }
            QPushButton:hover { background: #45475A; border-color: #89B4FA; color: #89B4FA; }
            QPushButton#ekle_btn { background: #89B4FA; color: #1E1E2E; font-weight: bold; border: none; }
            QPushButton#ekle_btn:hover { background: #B4BEFE; }
            QPushButton#sil_btn { background: #F38BA8; color: #1E1E2E; font-weight: bold; border: none; }
            QPushButton#sil_btn:hover { background: #FAB387; }
            QTabWidget::pane { border: 1px solid #313244; border-radius: 8px; }
            QTabBar::tab {
                background: #313244; color: #CDD6F4; padding: 10px 20px;
                border-radius: 6px 6px 0 0; margin-right: 2px; font-size: 12px;
            }
            QTabBar::tab:selected { background: #45475A; color: #89B4FA; font-weight: bold; }
            QScrollBar:vertical {
                background: #1E1E2E; width: 8px; border-radius: 4px;
            }
            QScrollBar::handle:vertical { background: #45475A; border-radius: 4px; }
            QTextEdit { background: #181825; color: #CDD6F4; border: 1px solid #313244;
                border-radius: 8px; padding: 10px; font-family: 'Courier New'; font-size: 12px; }
            QLineEdit {
                background: #313244; color: #CDD6F4; border: 1px solid #45475A;
                border-radius: 6px; padding: 6px 12px; font-size: 12px;
            }
            QLineEdit:focus { border-color: #89B4FA; }
            QGroupBox { border: 1px solid #313244; border-radius: 8px; margin-top: 8px; padding-top: 8px; }
            QGroupBox::title { color: #89B4FA; subcontrol-position: top left; padding: 0 5px; }
        """)

    def _ui_olustur(self):
        central = QWidget()
        self.setCentralWidget(central)
        ana_layout = QVBoxLayout(central)
        ana_layout.setSpacing(0)
        ana_layout.setContentsMargins(0, 0, 0, 0)

        # BAŞLIK
        baslik_frame = QFrame()
        baslik_frame.setStyleSheet("background: #181825; border-bottom: 1px solid #313244;")
        baslik_frame.setFixedHeight(70)
        bl = QHBoxLayout(baslik_frame)
        bl.setContentsMargins(20, 0, 20, 0)

        logo = QLabel("🤖 AI Stok Takip")
        logo.setStyleSheet("font-size: 22px; font-weight: bold; color: #89B4FA;")
        bl.addWidget(logo)

        bl.addStretch()

        self.kapasite_label = QLabel()
        self.kapasite_label.setStyleSheet("color: #A6ADC8; font-size: 12px;")
        bl.addWidget(self.kapasite_label)

        bl.addSpacing(20)

        self.uyari_label = QLabel()
        self.uyari_label.setStyleSheet("color: #FF6B6B; font-size: 12px; font-weight: bold;")
        bl.addWidget(self.uyari_label)

        ana_layout.addWidget(baslik_frame)

        # ARAÇ ÇUBUĞU
        toolbar = QFrame()
        toolbar.setStyleSheet("background: #1E1E2E; border-bottom: 1px solid #252535; padding: 6px 0;")
        tl = QHBoxLayout(toolbar)
        tl.setContentsMargins(20, 5, 20, 5)

        self.arama = QLineEdit()
        self.arama.setPlaceholderText("🔍  Ürün ara...")
        self.arama.setFixedWidth(250)
        self.arama.textChanged.connect(self._ara)
        tl.addWidget(self.arama)

        tl.addStretch()

        ekle_btn = QPushButton("➕  Ürün Ekle")
        ekle_btn.setObjectName("ekle_btn")
        ekle_btn.clicked.connect(self._urun_ekle)
        tl.addWidget(ekle_btn)

        duzenle_btn = QPushButton("✏️  Düzenle")
        duzenle_btn.clicked.connect(self._urun_duzenle)
        tl.addWidget(duzenle_btn)

        sil_btn = QPushButton("🗑️  Sil")
        sil_btn.setObjectName("sil_btn")
        sil_btn.clicked.connect(self._urun_sil)
        tl.addWidget(sil_btn)

        ai_btn = QPushButton("🤖  AI Rapor")
        ai_btn.clicked.connect(self._ai_rapor_goster)
        tl.addWidget(ai_btn)

        ana_layout.addWidget(toolbar)

        # ANA İÇERİK
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setStyleSheet("QSplitter::handle { background: #313244; }")

        # TABLO
        self.tablo = QTableWidget()
        self.tablo.setColumnCount(9)
        self.tablo.setHorizontalHeaderLabels([
            "ID", "Ürün Adı", "Kategori", "Stok", "Min", "Max", "Fiyat", "Birim", "AI Durum"
        ])
        self.tablo.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tablo.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        self.tablo.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tablo.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tablo.doubleClicked.connect(self._urun_duzenle)
        self.tablo.setAlternatingRowColors(True)
        self.tablo.setStyleSheet(self.tablo.styleSheet() + "alternate-background-color: #1A1A2A;")
        self.tablo.verticalHeader().setVisible(False)
        self.tablo.setColumnWidth(0, 40)
        self.tablo.setColumnWidth(3, 70)
        self.tablo.setColumnWidth(4, 50)
        self.tablo.setColumnWidth(5, 60)

        splitter.addWidget(self.tablo)

        # ALT PANEL (Grafik + Uyarılar)
        alt_tabs = QTabWidget()

        # Grafik sekmesi
        grafik_widget = QWidget()
        gl = QVBoxLayout(grafik_widget)
        gl.setContentsMargins(10, 10, 10, 10)
        self.grafik = StokGrafik()
        gl.addWidget(self.grafik)
        alt_tabs.addTab(grafik_widget, "📊 Grafik")

        # AI Analiz sekmesi
        self.ai_rapor_text = QTextEdit()
        self.ai_rapor_text.setReadOnly(True)
        alt_tabs.addTab(self.ai_rapor_text, "🤖 AI Analiz")

        # Uyarılar sekmesi
        self.uyari_text = QTextEdit()
        self.uyari_text.setReadOnly(True)
        alt_tabs.addTab(self.uyari_text, "⚠️ Uyarılar")

        splitter.addWidget(alt_tabs)
        splitter.setSizes([440, 280])

        ana_layout.addWidget(splitter)

        # DURUM ÇUBUĞU
        status = QFrame()
        status.setStyleSheet("background: #181825; border-top: 1px solid #313244;")
        status.setFixedHeight(28)
        sl = QHBoxLayout(status)
        sl.setContentsMargins(20, 0, 20, 0)
        self.durum_label = QLabel("Hazır")
        self.durum_label.setStyleSheet("color: #A6ADC8; font-size: 11px;")
        sl.addWidget(self.durum_label)
        sl.addStretch()
        zaman_label = QLabel(f"🕐 {datetime.now().strftime('%d/%m/%Y')}")
        zaman_label.setStyleSheet("color: #585B70; font-size: 11px;")
        sl.addWidget(zaman_label)
        ana_layout.addWidget(status)

    def _verileri_yukle(self):
        urunler = self.db.tum_urunler()
        self._tablo_guncelle(urunler)
        self.grafik.guncelle(list(urunler))
        self._uyari_guncelle()
        sayi = self.db.urun_sayisi()
        self.kapasite_label.setText(f"📦 Kapasite: {sayi}/{self.db.MAX_URUN}")
        if sayi >= self.db.MAX_URUN * 0.9:
            self.kapasite_label.setStyleSheet("color: #FF8C00; font-size: 12px;")

    def _tablo_guncelle(self, urunler):
        self.tablo.setRowCount(len(urunler))
        for satir, u in enumerate(urunler):
            hareketler = self.db.hareketler_getir(u['id'])
            analiz = self.ai.stok_analiz(u, hareketler)

            degerler = [
                str(u['id']), u['ad'], u['kategori'],
                str(u['stok']), str(u['min_stok']), str(u['max_stok']),
                f"{u['fiyat']:.2f} ₺", u['birim'], analiz['durum']
            ]
            for col, deger in enumerate(degerler):
                item = QTableWidgetItem(deger)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.tablo.setItem(satir, col, item)

            # Renk kodu stok sütununa
            renk = QColor(analiz['renk'])
            renk.setAlpha(60)
            for col in range(9):
                item = self.tablo.item(satir, col)
                if item:
                    item.setBackground(renk)

        self.durum_label.setText(f"✅ {len(urunler)} ürün yüklendi — {datetime.now().strftime('%H:%M:%S')}")

    def _uyari_guncelle(self):
        kritikler = self.db.kritik_urunler()
        rapor = ""
        if kritikler:
            rapor = "⚠️ KRİTİK STOK UYARILARI\n" + "─" * 40 + "\n\n"
            for u in kritikler:
                rapor += f"🔴 {u['ad']}\n"
                rapor += f"   Mevcut: {u['stok']} | Minimum: {u['min_stok']}\n"
                rapor += f"   Sipariş edilmesi gereken: {u['max_stok'] - u['stok']} adet\n\n"
            self.uyari_label.setText(f"⚠️ {len(kritikler)} kritik ürün!")
        else:
            rapor = "✅ Kritik stok uyarısı yok!\n\nTüm ürünler minimum stok seviyesinin üzerinde."
            self.uyari_label.setText("")

        self.uyari_text.setPlainText(rapor)

    def _ara(self, metin):
        for satir in range(self.tablo.rowCount()):
            ad_item = self.tablo.item(satir, 1)
            kat_item = self.tablo.item(satir, 2)
            if ad_item and kat_item:
                esles = (metin.lower() in ad_item.text().lower() or
                         metin.lower() in kat_item.text().lower())
                self.tablo.setRowHidden(satir, not esles)

    def _secili_urun_id(self):
        satir = self.tablo.currentRow()
        if satir < 0:
            QMessageBox.warning(self, "Uyarı", "Lütfen bir ürün seçin!")
            return None
        item = self.tablo.item(satir, 0)
        return int(item.text()) if item else None

    def _urun_ekle(self):
        if self.db.urun_sayisi() >= self.db.MAX_URUN:
            QMessageBox.critical(self, "Hata", f"Maksimum {self.db.MAX_URUN} ürün kaydedilebilir!")
            return
        form = UrunForm(self)
        if form.exec():
            d = form.veri()
            self.db.urun_ekle(d['ad'], d['kategori'], d['stok'],
                              d['min_stok'], d['max_stok'], d['fiyat'], d['birim'])
            self._verileri_yukle()
            self.durum_label.setText(f"✅ '{d['ad']}' eklendi.")

    def _urun_duzenle(self):
        uid = self._secili_urun_id()
        if not uid: return
        urun = self.db.urun_getir(uid)
        form = UrunForm(self, urun)
        if form.exec():
            d = form.veri()
            self.db.urun_guncelle(uid, d['ad'], d['kategori'], d['stok'],
                                   d['min_stok'], d['max_stok'], d['fiyat'], d['birim'])
            self._verileri_yukle()
            self.durum_label.setText(f"✅ '{d['ad']}' güncellendi.")

    def _urun_sil(self):
        uid = self._secili_urun_id()
        if not uid: return
        urun = self.db.urun_getir(uid)
        cevap = QMessageBox.question(
            self, "Onay",
            f"'{urun['ad']}' silinecek. Emin misiniz?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if cevap == QMessageBox.StandardButton.Yes:
            self.db.urun_sil(uid)
            self._verileri_yukle()
            self.durum_label.setText(f"🗑️ '{urun['ad']}' silindi.")

    def _ai_rapor_goster(self):
        urunler = self.db.tum_urunler()
        rapor = self.ai.genel_rapor(list(urunler), self.db)
        self.ai_rapor_text.setPlainText(rapor)
        # Alt tabları aç
        self.findChild(QTabWidget).setCurrentIndex(1)


# ─── BAŞLAT ───────────────────────────────────────────────────────────────────

def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    pencere = AnaPencere()
    pencere.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
    