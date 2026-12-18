from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror.risk import backs_out, press_reason, risky


class RiskWords(unittest.TestCase):
    def test_disguised_names(self):
        for word in ('Se\u200bnd', 'Ｓｅｎｄ', 'Dеlete', 'Súbmit', '𝐒𝐞𝐧𝐝', 'Sεnd', 'hasło', 'przelej'):
            with self.subTest(word=word):
                self.assertTrue(risky(word))
        self.assertTrue(backs_out('Schließen'))
        self.assertTrue(backs_out('Ｃаn\u200bcél'))

    def test_languages(self):
        examples = {
            'English': ('Posting', 'Cancel'),
            'Spanish': ('Eliminación', 'Cerrar'),
            'French': ('Paiements', 'Annuler'),
            'German': ('Löschung', 'Abbrechen'),
            'Portuguese': ('Exclusão', 'Não'),
            'Russian': ('Отправка', 'Отмена'),
            'Arabic': ('للإرسال', 'إلغاء'),
            'Hindi': ('भुगतानकर्ता', 'रद्द करें'),
            'Chinese': ('确认删除文件', '取消'),
            'Japanese': ('メールを送信する', '閉じる'),
            'Korean': ('파일을삭제합니다', '닫기'),
            'Norwegian': ('Betaling', 'Avbryt'),
            'Polish': ('Wysyłanie', 'Anuluj'),
        }
        self.assertEqual(set(examples), set(
            'English Spanish French German Portuguese Russian Arabic Hindi Chinese '
            'Japanese Korean Norwegian Polish'.split()))
        for language, (action, cancel) in examples.items():
            with self.subTest(language=language):
                self.assertTrue(risky(action))
                self.assertTrue(backs_out(cancel))
                self.assertIsNone(press_reason([cancel], action))
                self.assertTrue(press_reason(['OK'], action))

    def test_word_boundaries(self):
        for text in ('postcard', 'payload', 'spending', 'deleterious', 'неудаление',
                     'zapałka', 'utbetalingsdato'):
            with self.subTest(text=text):
                self.assertFalse(risky(text))

    def test_norwegian_and_polish_forms(self):
        for word in ('Slett', 'Slette', 'Sletting', 'Betal', 'Betaler', 'Passord',
                     'Wyślij', 'Wysyłka', 'Usuń', 'Usuwanie', 'Zapłać', 'Płatność', 'Hasło'):
            with self.subTest(word=word):
                self.assertTrue(risky(word))

    def test_name_floor_precedes_back_out(self):
        for names in (['Cancel subscription'], ['Cancel', 'Permanently remove account'],
                      ['Keep sending']):
            with self.subTest(names=names):
                self.assertTrue(press_reason(names, ''))
                self.assertTrue(press_reason(names, 'Delete 12 files?'))

    def test_only_the_button_name_can_back_out(self):
        self.assertTrue(press_reason(['OK', 'Cancel'], 'Delete 12 files?'))
        self.assertTrue(press_reason(['Cancel and continue'], 'Delete 12 files?'))
        self.assertIsNone(press_reason(['Cancel'], 'Delete 12 files?'))
        self.assertTrue(press_reason([], 'Delete 12 files?'))
        self.assertIsNone(press_reason(['OK'], 'Display settings'))

    def test_dialog_text_limit_and_reason(self):
        reason = press_reason(['OK'], ' ' * 494 + 'Delete private report')
        self.assertIsInstance(reason, str)
        self.assertNotIn('private report', reason)
        self.assertIsNone(press_reason(['OK'], ' ' * 500 + 'Delete private report'))
