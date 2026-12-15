#!/usr/bin/env python3

import unittest
import shutil
import os
import re
import sys
import tarfile
import tempfile
import zipfile
import xml.etree.ElementTree as ET

import mutagen
import mutagen.apev2

from libmat2 import pdf, images, audio, office, parser_factory, torrent, harmless
from libmat2 import check_dependencies, video, archive, web, epub


class TestCheckDependencies(unittest.TestCase):
    def test_deps(self):
        ret = check_dependencies()
        for key, value in ret.items():
            if value['required']:
                self.assertTrue(value['found'], "The value for %s is False" % key)


class TestParserFactory(unittest.TestCase):
    def test_subsubcalss(self):
        """ Test that our module auto-detection is handling sub-sub-classes """
        parser, mimetype = parser_factory.get_parser('./tests/data/dirty.mp3')
        self.assertEqual(mimetype, 'audio/mpeg')
        self.assertEqual(parser.__class__, audio.MP3Parser)

    def test_tarfile_double_extension_handling(self):
        """ Test that our module auto-detection is handling sub-sub-classes """
        with tarfile.TarFile.open('./tests/data/dirty.tar.bz2', 'w:bz2') as zout:
            zout.add('./tests/data/dirty.jpg')
        parser, mimetype = parser_factory.get_parser('./tests/data/dirty.tar.bz2')
        self.assertEqual(mimetype, 'application/x-tar+bz2')
        os.remove('./tests/data/dirty.tar.bz2')


class TestParameterInjection(unittest.TestCase):
    def test_ver_injection(self):
        shutil.copy('./tests/data/dirty.png', './-ver')
        p = images.PNGParser('-ver')
        meta = p.get_meta()
        self.assertEqual(meta['Comment'], 'This is a comment, be careful!')
        self.assertEqual(meta['ModifyDate'], "2018:03:20 21:59:25")
        os.remove('-ver')

    def test_ffmpeg_injection(self):
        try:
            video._get_ffmpeg_path()
        except RuntimeError:
            raise unittest.SkipTest

        shutil.copy('./tests/data/dirty.avi', './--output')
        p = video.AVIParser('--output')
        meta = p.get_meta()
        self.assertEqual(meta['Software'], 'MEncoder SVN-r33148-4.0.1')
        os.remove('--output')

    def test_ffmpeg_injection_complete_path(self):
        try:
            video._get_ffmpeg_path()
        except RuntimeError:
            raise unittest.SkipTest

        shutil.copy('./tests/data/dirty.avi', './tests/data/ --output.avi')
        p = video.AVIParser('./tests/data/ --output.avi')
        meta = p.get_meta()
        self.assertEqual(meta['Software'], 'MEncoder SVN-r33148-4.0.1')
        self.assertTrue(p.remove_all())
        os.remove('./tests/data/ --output.avi')
        os.remove('./tests/data/ --output.cleaned.avi')


class TestUnsupportedEmbeddedFiles(unittest.TestCase):
    def test_odt_with_py(self):
        shutil.copy('./tests/data/embedded.odt', './tests/data/clean.odt')
        p = office.LibreOfficeParser('./tests/data/clean.odt')
        self.assertFalse(p.remove_all())
        os.remove('./tests/data/clean.odt')

    def test_docx_with_py(self):
        shutil.copy('./tests/data/embedded.docx', './tests/data/clean.docx')
        p = office.MSOfficeParser('./tests/data/clean.docx')
        self.assertFalse(p.remove_all())
        os.remove('./tests/data/clean.docx')


class TestGetMeta(unittest.TestCase):
    def test_pdf(self):
        p = pdf.PDFParser('./tests/data/dirty.pdf')
        meta = p.get_meta()
        self.assertEqual(meta['producer'], 'pdfTeX-1.40.14')
        self.assertEqual(meta['creator'], "'Certified by IEEE PDFeXpress at 03/19/2016 2:56:07 AM'")
        self.assertEqual(meta['DocumentID'], "uuid:4a1a79c8-404e-4d38-9580-5bc081036e61")
        self.assertEqual(meta['PTEX.Fullbanner'], "This is pdfTeX, Version "
                "3.1415926-2.5-1.40.14 (TeX Live 2013/Debian) kpathsea "
                "version 6.1.1")

    def test_torrent(self):
        p = torrent.TorrentParser('./tests/data/dirty.torrent')
        meta = p.get_meta()
        self.assertEqual(meta['created by'], b'mktorrent 1.0')
        # the tracker URL is kept, but must be reported since it can embed a
        # private-tracker passkey
        self.assertEqual(meta['announce'], b'udp://tracker.torrent.eu.org:451')

    def test_png(self):
        p = images.PNGParser('./tests/data/dirty.png')
        meta = p.get_meta()
        self.assertEqual(meta['Comment'], 'This is a comment, be careful!')
        self.assertEqual(meta['ModifyDate'], "2018:03:20 21:59:25")

    def test_jpg(self):
        p = images.JPGParser('./tests/data/dirty.jpg')
        meta = p.get_meta()
        self.assertEqual(meta['Comment'], 'Created with GIMP')

    def test_webp(self):
        p = images.WEBPParser('./tests/data/dirty.webp')
        meta = p.get_meta()
        self.assertEqual(meta['Warning'], '[minor] Improper EXIF header')

    def test_avif(self):
        p = images.AVIFParser('./tests/data/dirty.avif')
        meta = p.get_meta()
        self.assertEqual(meta['Artist'], 'jvoisin')
        self.assertEqual(meta['Description'], 'This is a comment, be careful!')

    def test_jxl(self):
        p = images.JXLParser('./tests/data/dirty.jxl')
        meta = p.get_meta()
        self.assertEqual(meta['Artist'], 'jvoisin')
        self.assertEqual(meta['Description'], 'This is a comment, be careful!')

    def test_ppm(self):
        p = images.PPMParser('./tests/data/dirty.ppm')
        meta = p.get_meta()
        self.assertEqual(meta['1'], '# A metadata')
        self.assertEqual(meta['4'], '# And an other one')
        self.assertEqual(meta['6'], '# and a final one here')

        self.assertTrue(p.remove_all())
        with open(p.output_filename, 'rb') as f:
            self.assertEqual(f.read(), b'P3\n3 2 1\n'
                             b'1 0 1   0 1 0   0 0 1\n'
                             b'1 1 0   1 0 1   1 0 0\n\n')
        os.remove(p.output_filename)

        with tempfile.NamedTemporaryFile(suffix='.ppm') as binary:
            binary.write(b'P6\n1 1\n255\n\x00#\xff')
            binary.flush()
            p = images.PPMParser(binary.name)
            self.assertTrue(p.remove_all())
            with open(p.output_filename, 'rb') as f:
                self.assertEqual(f.read(), b'P6\n1 1\n255\n\x00#\xff')
            os.remove(p.output_filename)

    def test_tiff(self):
        p = images.TiffParser('./tests/data/dirty.tiff')
        meta = p.get_meta()
        self.assertEqual(meta['Make'], 'OLYMPUS IMAGING CORP.')
        self.assertEqual(meta['Model'], 'C7070WZ')
        self.assertEqual(meta['ModifyDate'], '2005:12:26 17:09:35')

    def test_wav(self):
        p = audio.WAVParser('./tests/data/dirty.wav')
        meta = p.get_meta()
        self.assertEqual(meta['Artist'], 'jvoisin')

    def test_mp3(self):
        p = audio.MP3Parser('./tests/data/dirty.mp3')
        meta = p.get_meta()
        self.assertEqual(meta['TXXX:I am a'], 'various comment')

    def test_ogg(self):
        p = audio.OGGParser('./tests/data/dirty.ogg')
        meta = p.get_meta()
        self.assertEqual(meta['title'], 'I am so')

    def test_flac(self):
        p = audio.FLACParser('./tests/data/dirty.flac')
        meta = p.get_meta()
        self.assertEqual(meta['title'], 'I am so')
        self.assertEqual(meta['Cover 0'], {'Comment': 'Created with GIMP'})

    def test_docx(self):
        p = office.MSOfficeParser('./tests/data/dirty.docx')
        meta = p.get_meta()
        self.assertEqual(meta['docProps/core.xml']['cp:lastModifiedBy'], 'Julien Voisin')
        self.assertEqual(meta['docProps/core.xml']['dc:creator'], 'julien voisin')
        self.assertEqual(meta['docProps/app.xml']['Application'], 'LibreOffice/5.4.5.1$Linux_X86_64 LibreOffice_project/40m0$Build-1')

    def test_libreoffice(self):
        p = office.LibreOfficeParser('./tests/data/dirty.odt')
        meta = p.get_meta()
        self.assertEqual(meta['meta.xml']['meta:initial-creator'], 'jvoisin ')
        self.assertEqual(meta['meta.xml']['meta:creation-date'], '2011-07-26T03:27:48')
        self.assertEqual(meta['meta.xml']['meta:generator'], 'LibreOffice/3.3$Unix LibreOffice_project/330m19$Build-202')

        p = office.LibreOfficeParser('./tests/data/weird_producer.odt')
        meta = p.get_meta()
        self.assertEqual(meta['mimetype']['create_system'], 'Windows')
        self.assertEqual(meta['mimetype']['comment'], b'YAY FOR COMMENTS')

    def test_txt(self):
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.txt')
        self.assertEqual(mimetype, 'text/plain')
        meta = p.get_meta()
        self.assertEqual(meta, {})

    def test_zip(self):
        with zipfile.ZipFile('./tests/data/dirty.zip', 'w') as zout:
            zout.write('./tests/data/dirty.flac',
                       compress_type = zipfile.ZIP_STORED)
            zout.write('./tests/data/dirty.docx',
                       compress_type = zipfile.ZIP_DEFLATED)
            zout.write('./tests/data/dirty.jpg',
                       compress_type = zipfile.ZIP_BZIP2)
            zout.write('./tests/data/dirty.txt',
                       compress_type = zipfile.ZIP_LZMA)
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.zip')
        self.assertEqual(mimetype, 'application/zip')
        meta = p.get_meta()
        self.assertEqual(meta['tests/data/dirty.flac']['comments'], 'Thank you for using MAT !')
        self.assertEqual(meta['tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')

        with zipfile.ZipFile('./tests/data/dirty.zip') as zipin:
            members = {
                'tests/data/dirty.flac' : zipfile.ZIP_STORED,
                'tests/data/dirty.docx': zipfile.ZIP_DEFLATED,
                'tests/data/dirty.jpg' : zipfile.ZIP_BZIP2,
                'tests/data/dirty.txt' : zipfile.ZIP_LZMA,
            }
            for k, v in members.items():
                self.assertEqual(zipin.getinfo(k).compress_type, v)

        os.remove('./tests/data/dirty.zip')

    def test_wmv(self):
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.wmv')
        self.assertEqual(mimetype, 'video/x-ms-wmv')
        meta = p.get_meta()
        self.assertEqual(meta['EncodingSettings'], 'Lavf52.103.0')

    def test_gif(self):
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.gif')
        self.assertEqual(mimetype, 'image/gif')
        meta = p.get_meta()
        self.assertEqual(meta['Comment'], 'this is a test comment')

    def test_epub(self):
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.epub')
        self.assertEqual(mimetype, 'application/epub+zip')
        meta = p.get_meta()
        self.assertEqual(meta['OEBPS/content.opf']['dc:creator'], 'Dorothy L. Sayers')
        self.assertEqual(meta['OEBPS/toc.ncx']['dtb:generator'], 'Ebookmaker 0.4.0a5 by Marcello Perathoner <webmaster@gutenberg.org>')
        self.assertEqual(meta['OEBPS/@public@vhost@g@gutenberg@html@files@58820@58820-h@images@shield25.jpg']['CreatorTool'], 'Adobe Photoshop CS5 Macintosh')
        self.assertEqual(meta['OEBPS/@public@vhost@g@gutenberg@html@files@58820@58820-h@58820-h-2.htm.html']['generator'], 'Ebookmaker 0.4.0a5 by Marcello Perathoner <webmaster@gutenberg.org>')

    def test_css(self):
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.css')
        self.assertEqual(mimetype, 'text/css')
        meta = p.get_meta()
        self.assertEqual(meta['author'], 'jvoisin')
        self.assertEqual(meta['version'], '1.0')
        self.assertEqual(meta['harmful data'], 'underline is cool')

    def test_tar(self):
        with tarfile.TarFile('./tests/data/dirty.tar', 'w') as tout:
            tout.add('./tests/data/dirty.flac')
            tout.add('./tests/data/dirty.docx')
            tout.add('./tests/data/dirty.jpg')
        p, mimetype = parser_factory.get_parser('./tests/data/dirty.tar')
        self.assertEqual(mimetype, 'application/x-tar')
        meta = p.get_meta()
        self.assertEqual(meta['./tests/data/dirty.flac']['comments'], 'Thank you for using MAT !')
        self.assertEqual(meta['./tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')
        os.remove('./tests/data/dirty.tar')

    def test_svg(self):
        p = images.SVGParser('./tests/data/weird.svg')
        self.assertEqual(p.get_meta()['Xmlns'], 'http://www.w3.org/1337/svg')

    def test_aiff(self):
        p = audio.AIFFParser('./tests/data/dirty.aiff')
        meta = p.get_meta()
        self.assertEqual(meta['Name'], 'I am so')

    def test_heic(self):
        p = images.HEICParser('./tests/data/dirty.heic')
        meta = p.get_meta()
        self.assertEqual(meta['ProfileCopyright'], 'Public Domain')
        self.assertEqual(meta['ProfileDescription'], 'GIMP built-in sRGB')


class TestRemovingThumbnails(unittest.TestCase):
    def test_odt(self):
        shutil.copy('./tests/data/revision.odt', './tests/data/clean.odt')

        zipin = zipfile.ZipFile(os.path.abspath('./tests/data/clean.odt'))
        self.assertIn('Thumbnails/thumbnail.png', zipin.namelist())
        zipin.close()

        p = office.LibreOfficeParser('./tests/data/clean.odt')
        self.assertTrue(p.remove_all())

        zipin = zipfile.ZipFile(os.path.abspath('./tests/data/clean.cleaned.odt'))
        self.assertNotIn('Thumbnails/thumbnail.png', zipin.namelist())
        zipin.close()

        os.remove('./tests/data/clean.cleaned.odt')
        os.remove('./tests/data/clean.odt')


class TestRevisionsCleaning(unittest.TestCase):
    def test_msoffice_revision_metadata_in_non_document_part(self):
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                                <wx:footnotes xmlns:wx="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                                    <wx:footnote wx:id="1">
                                        <wx:p><wx:del wx:id="2" wx:author="Reviewer" wx:date="2026-01-01T00:00:00Z"><wx:r><wx:delText>secret</wx:delText></wx:r></wx:del>
                                        <wx:ins wx:id="3" wx:author="Reviewer" wx:date="2026-01-01T00:00:00Z"><wx:r><wx:t>kept</wx:t></wx:r></wx:ins>
                                        <wx:rPrChange wx:id="4" wx:author="Reviewer" wx:date="2026-01-01T00:00:00Z"><wx:rPr><wx:b/></wx:rPr></wx:rPrChange></wx:p>
                                    </wx:footnote>
                                </wx:footnotes>''')
            xml_file.flush()

            self.assertTrue(office.MSOfficeParser._MSOfficeParser__remove_revisions(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertNotIn(b'secret', content)
            self.assertIn(b'kept', content)
            self.assertNotIn(b'Reviewer', content)
            self.assertNotIn(b'rPrChange', content)

    def test_msoffice_randomize_creationId(self):
        # A non-`p14` prefix on the powerpoint/2010 namespace to make sure the
        # element is matched by its namespace URI, not the prefix convention.
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                <p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                                xmlns:foo="http://schemas.microsoft.com/office/powerpoint/2010/main">
                    <foo:creationId val="123456789"/>
                </p:presentation>''')
            xml_file.flush()

            self.assertTrue(office.MSOfficeParser._MSOfficeParser__randomize_creationId(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertIn(b'creationId', content)
            self.assertNotIn(b'123456789', content)

    def test_msoffice_randomize_creationId_without_namespace(self):
        # No powerpoint/2010 namespace: the method must be a no-op success.
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'<?xml version="1.0"?><root><creationId val="1"/></root>')
            xml_file.flush()

            self.assertTrue(office.MSOfficeParser._MSOfficeParser__randomize_creationId(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                self.assertIn(b'val="1"', cleaned.read())

    def test_msoffice_randomize_sldMasterId(self):
        # A non-`p` prefix on the presentationml namespace to make sure the
        # element is matched by its namespace URI, not the prefix convention.
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                <bar:presentation xmlns:bar="http://schemas.openxmlformats.org/presentationml/2006/main">
                    <bar:sldMasterIdLst><bar:sldMasterId id="2147483648"/></bar:sldMasterIdLst>
                </bar:presentation>''')
            xml_file.flush()

            self.assertTrue(office.MSOfficeParser._MSOfficeParser__randomize_sldMasterId(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertIn(b'sldMasterId', content)
            self.assertNotIn(b'2147483648', content)

            # The new id has to stay in the range of ST_SlideMasterId
            for _ in range(100):
                self.assertTrue(office.MSOfficeParser._MSOfficeParser__randomize_sldMasterId(
                    xml_file.name))
                tag = '{http://schemas.openxmlformats.org/presentationml/2006/main}sldMasterId'
                new_id = int(next(ET.parse(xml_file.name).iter(tag)).get('id'))
                self.assertTrue(2**31 <= new_id < 2**32, new_id)

    def test_msoffice_randomize_sldMasterId_without_namespace(self):
        # No presentationml namespace: the method must be a no-op success.
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'<?xml version="1.0"?><root><sldMasterId id="1"/></root>')
            xml_file.flush()

            self.assertTrue(office.MSOfficeParser._MSOfficeParser__randomize_sldMasterId(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                self.assertIn(b'id="1"', cleaned.read())

    def test_libreoffice(self):
        with zipfile.ZipFile('./tests/data/revision.odt') as zipin:
            c = zipin.open('content.xml')
            r = c.read()
            self.assertIn(b'tracked-changes', r)

        shutil.copy('./tests/data/revision.odt', './tests/data/clean.odt')
        p = office.LibreOfficeParser('./tests/data/clean.odt')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/clean.cleaned.odt') as zipin:
            self.assertNotIn('settings.xml', zipin.namelist())
            c = zipin.open('content.xml')
            r = c.read()
            self.assertNotIn(b'tracked-changes', r)
            self.assertNotIn(b'change-info', r)
            self.assertNotIn(b'Unknown Author', r)
            self.assertNotIn(b'change-start', r)
            self.assertNotIn(b'change-end', r)

        os.remove('./tests/data/clean.odt')
        os.remove('./tests/data/clean.cleaned.odt')

    def test_libreoffice_spreadsheet_revisions(self):
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                                <office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
                                    <office:body><office:spreadsheet>
                                        <table:tracked-changes><table:cell-content-change table:id="ct1">
                                            <office:change-info><dc:creator>Reviewer</dc:creator><dc:date>2026-01-01T00:00:00</dc:date></office:change-info>
                                            <table:previous><table:change-track-table-cell><text:p>secret</text:p></table:change-track-table-cell></table:previous>
                                        </table:cell-content-change></table:tracked-changes>
                                        <table:table table:name="Sheet1"><table:table-row><table:table-cell><text:p>kept</text:p></table:table-cell></table:table-row></table:table>
                                    </office:spreadsheet></office:body>
                                </office:document-content>''')
            xml_file.flush()

            self.assertTrue(office.LibreOfficeParser._LibreOfficeParser__remove_revisions(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertNotIn(b'tracked-changes', content)
            self.assertNotIn(b'Reviewer', content)
            self.assertNotIn(b'secret', content)
            self.assertIn(b'kept', content)

    def test_libreoffice_revisions_keep_inserted_text(self):
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                                <office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
                                    <office:body><office:text>
                                        <text:tracked-changes><text:changed-region text:id="ct1"><text:insertion>
                                            <office:change-info><dc:creator>Reviewer</dc:creator><dc:date>2026-01-01T00:00:00</dc:date></office:change-info>
                                        </text:insertion></text:changed-region></text:tracked-changes>
                                        <text:p>Before <text:change-start text:change-id="ct1"/>inserted words<text:change-end text:change-id="ct1"/> after</text:p>
                                    </office:text></office:body>
                                </office:document-content>''')
            xml_file.flush()

            self.assertTrue(office.LibreOfficeParser._LibreOfficeParser__remove_revisions(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertNotIn(b'tracked-changes', content)
            self.assertNotIn(b'change-start', content)
            self.assertNotIn(b'change-end', content)
            self.assertNotIn(b'Reviewer', content)
            # the inserted text and the text around the markers is document
            # content, and must survive the removal of the inline markers
            self.assertIn(b'Before', content)
            self.assertIn(b'inserted words', content)
            self.assertIn(b'after', content)

    def test_libreoffice_annotations(self):
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                                <office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" xmlns:loext="urn:oasis:names:tc:openoffice:xmlns:loext:1.0">
                                    <office:body><office:text><text:p>
                                        <office:annotation office:name="a1"><dc:creator>Reviewer</dc:creator><dc:date>2026-01-01T00:00:00</dc:date><meta:date-string>January 1, 2026</meta:date-string><loext:sender-initials>RV</loext:sender-initials><text:p>comment body</text:p></office:annotation>
                                        <office:annotation-end office:name="a1"/>visible</text:p></office:text></office:body>
                                </office:document-content>''')
            xml_file.flush()

            self.assertTrue(office.LibreOfficeParser._LibreOfficeParser__remove_annotations(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertNotIn(b'Reviewer', content)
            self.assertNotIn(b'January 1, 2026', content)
            # ODF 1.2 Extended, the common LibreOffice format, stores comment
            # initials as `loext:sender-initials`; they must be gone too
            self.assertNotIn(b'sender-initials', content)
            self.assertNotIn(b'RV', content)
            # the whole comment is dropped, along with its paired end marker
            self.assertNotIn(b'comment body', content)
            self.assertNotIn(b'annotation', content)
            # but the commented-on document text must be preserved
            self.assertIn(b'visible', content)

    def test_libreoffice_annotations_keep_mathml(self):
        # An embedded formula object is stored as `Object N/content.xml`, so it
        # goes through the same cleanup; MathML's `annotation` holds the formula
        # source and must not be mistaken for an ODF comment `office:annotation`.
        with tempfile.NamedTemporaryFile(suffix='.xml') as xml_file:
            xml_file.write(b'''<?xml version="1.0"?>
                                <math xmlns="http://www.w3.org/1998/Math/MathML">
                                    <semantics>
                                        <mrow><msup><mi>x</mi><mn>2</mn></msup></mrow>
                                        <annotation encoding="StarMath 5.0">x^2</annotation>
                                    </semantics>
                                </math>''')
            xml_file.flush()

            self.assertTrue(office.LibreOfficeParser._LibreOfficeParser__remove_annotations(
                xml_file.name))

            with open(xml_file.name, 'rb') as cleaned:
                content = cleaned.read()
            self.assertIn(b'annotation', content)
            self.assertIn(b'x^2', content)
            self.assertIn(b'msup', content)

    def test_msoffice(self):
        with zipfile.ZipFile('./tests/data/revision.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()
            r = b'<w:ins w:id="1" w:author="Unknown Author" w:date="2018-06-28T23:48:00Z">'
            self.assertIn(r, content)

        shutil.copy('./tests/data/revision.docx', './tests/data/revision_clean.docx')
        p = office.MSOfficeParser('./tests/data/revision_clean.docx')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/revision_clean.cleaned.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()
            r = b'<w:ins w:id="1" w:author="Unknown Author" w:date="2018-06-28T23:48:00Z">'
            self.assertNotIn(r, content)

        os.remove('./tests/data/revision_clean.docx')
        os.remove('./tests/data/revision_clean.cleaned.docx')

    def test_msoffice_move(self):
        with zipfile.ZipFile('./tests/data/revision_move.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()
            r = b'<w:moveFrom w:id="31" w:author="Alice Reviewer" w:date="2026-01-02T10:00:00Z">'
            self.assertIn(r, content)

        shutil.copy('./tests/data/revision_move.docx', './tests/data/revision_move_clean.docx')
        p = office.MSOfficeParser('./tests/data/revision_move_clean.docx')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/revision_move_clean.cleaned.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()
            self.assertNotIn(b'moveFrom', content)
            self.assertNotIn(b'moveTo', content)
            self.assertNotIn(b'Alice Reviewer', content)
            # The moved text is kept, once, at the destination, and the run
            # that followed the `w:moveTo` is still after it.
            self.assertEqual(content.count(b'The budget figures are confidential.'), 1)
            self.assertLess(content.index(b'The budget figures are confidential.'),
                            content.index(b'Trailing text stays last.'))
            self.assertNotIn(b'move12345', content)
            # the moved text is part of the document, only the copy that the
            # move left behind at its source has to go
            self.assertEqual(content.count(b'The budget figures are confidential.'), 1)

        os.remove('./tests/data/revision_move_clean.docx')
        os.remove('./tests/data/revision_move_clean.cleaned.docx')


class TestAppendedTagsCleaning(unittest.TestCase):
    """ APEv2 and ID3v1 blocks are appended after the audio data, and aren't
    the primary tag of any of those containers. """

    @staticmethod
    def __append_apev2(filename: str) -> None:
        tag = mutagen.apev2.APEv2()
        tag['Artist'] = 'jvoisin'
        tag['Comment'] = 'I am an appended tag'
        tag.save(filename)

    @staticmethod
    def __append_id3v1(filename: str) -> None:
        # mutagen refuses to write ID3 on non-ID3 containers, hence the
        # handrolled 128 bytes: TAG, title, artist, album, year, comment, genre
        tag = b'TAG'
        for value, size in (('I am so', 30), ('jvoisin', 30), ('harmfull', 30),
                            ('1337', 4), ('I am an appended tag', 30)):
            tag += value.encode('utf-8').ljust(size, b'\x00')
        with open(filename, 'ab') as f:
            f.write(tag + b'\xff')

    def __leftovers(self, extension: str, parser, append, needles) -> list:
        """ Clean a file carrying an appended tag, and return the needles that
        are still in it. Printing the whole file on failure isn't helpful. """
        target = './tests/data/appended.' + extension
        shutil.copy('./tests/data/dirty.' + extension, target)
        append(target)

        p = parser(target)
        self.assertTrue(p.remove_all())

        with open(p.output_filename, 'rb') as f:
            content = f.read()

        # the cleaned file must still be a readable audio file
        self.assertIsNotNone(mutagen.File(p.output_filename))

        os.remove(target)
        os.remove(p.output_filename)
        return [n.decode('utf-8') for n in needles if n in content]

    def test_apev2(self):
        needles = (b'APETAGEX', b'I am an appended tag')
        for extension, parser in (('mp3', audio.MP3Parser),
                                  ('ogg', audio.OGGParser),
                                  ('flac', audio.FLACParser)):
            with self.subTest(extension=extension):
                left = self.__leftovers(extension, parser,
                                        self.__append_apev2, needles)
                self.assertEqual(left, [])

    def test_id3v1(self):
        needles = (b'I am an appended tag', )
        for extension, parser in (('ogg', audio.OGGParser),
                                  ('flac', audio.FLACParser)):
            with self.subTest(extension=extension):
                left = self.__leftovers(extension, parser,
                                        self.__append_id3v1, needles)
                self.assertEqual(left, [])

    def test_vendor_string(self):
        for extension, parser in (('ogg', audio.OGGParser),
                                  ('flac', audio.FLACParser)):
            with self.subTest(extension=extension):
                target = './tests/data/vendor.' + extension
                shutil.copy('./tests/data/dirty.' + extension, target)

                self.assertNotEqual(mutagen.File(target).tags.vendor, '')

                p = parser(target)
                self.assertTrue(p.remove_all())

                self.assertEqual(mutagen.File(p.output_filename).tags.vendor, '')

                os.remove(target)
                os.remove(p.output_filename)


class TestCleaning(unittest.TestCase):
    data = [{
        'name': 'pdf',
        'parser': pdf.PDFParser,
        'meta': {'producer': 'pdfTeX-1.40.14'},
        'expected_meta': {'creation-date': -1, 'format': 'PDF-1.5', 'mod-date': -1},
        }, {
            'name': 'png',
            'parser': images.PNGParser,
            'meta': {'Comment': 'This is a comment, be careful!'},
            'expected_meta': {},
        }, {
            'name': 'jpg',
            'parser': images.JPGParser,
            'meta': {'Comment': 'Created with GIMP'},
            'expected_meta': {},
        #}, {
        #    'name': 'webp',
        #    'parser': images.WEBPParser,
        #    'meta': {'Warning': '[minor] Improper EXIF header'},
        #    'expected_meta': {},
        }, {
            'name': 'wav',
            'parser': audio.WAVParser,
            'meta': {'Comment': 'Zomg, a comment!'},
            'expected_meta': {},
        }, {
            'name': 'aiff',
            'parser': audio.AIFFParser,
            'meta': {'Annotation': 'Thank you for using MAT !'},
            'expected_meta': {},
        },
        {
            'name': 'mp3',
            'parser': audio.MP3Parser,
            'meta': {'TXXX:I am a': 'various comment'},
            'expected_meta': {},
        }, {
            'name': 'ogg',
            'parser': audio.OGGParser,
            'meta': {'title': 'I am so'},
            'expected_meta': {},
        }, {
            'name': 'flac',
            'parser': audio.FLACParser,
            'meta': {'title': 'I am so'},
            'expected_meta': {},
        }, {
            'name': 'docx',
            'parser': office.MSOfficeParser,
            'meta': {'word/media/image1.png' :
               {'Comment': 'This is a comment, be careful!',
                'ModifyDate': '2018:03:20 21:59:25',
                'PixelUnits': 'meters',
                'PixelsPerUnitX': 2835,
                'PixelsPerUnitY': 2835,
                'create_system': 'Weird',
                'date_time': '2018-03-31 13:15:38'} ,
               },
            'expected_meta': {},
        }, {
            'name': 'odt',
            'parser': office.LibreOfficeParser,
            'meta': {
                'Pictures/1000000000000032000000311EC5314D.png': {
                    'create_system': 'Weird',
                    'date_time': '2011-07-26 02:40:16',
                    'PixelsPerUnitX': 4847,
                    'PixelsPerUnitY': 4760,
                    'PixelUnits': 'meters',
                    },
                },
            'expected_meta': {},
        },{
            'name': 'tiff',
            'parser': images.TiffParser,
            'meta': {'Model': 'C7070WZ'},
            'expected_meta':
             {'Orientation': 'Horizontal (normal)',
                  'ResolutionUnit': 'inches',
                  'XResolution': 72,
                  'YResolution': 72}
        },{
            'name': 'avif',
            'parser': images.AVIFParser,
            'meta': {'Description': 'This is a comment, be careful!'},
            'expected_meta': {},
        },{
            'name': 'jxl',
            'parser': images.JXLParser,
            'meta': {'Description': 'This is a comment, be careful!'},
            'expected_meta': {},
        },{
            'name': 'torrent',
            'parser': torrent.TorrentParser,
            'meta': {'created by': b'mktorrent 1.0', 'creation date': 1522397702},
            'expected_meta': {
                'announce': b'udp://tracker.torrent.eu.org:451',
                'announce-list': [[b'udp://tracker.torrent.eu.org:451'],
                                  [b'udp://tracker.coppersurfer.tk:6969']],
            },
        }, {
            'name': 'odf',
            'parser': office.LibreOfficeParser,
            'meta': {'meta.xml': {'create_system': 'Weird', 'date_time':
                '2018-04-22 22:20:24', 'meta:initial-creator': 'Julien Voisin',
                'meta:creation-date': '2018-04-23T00:18:59.438231281',
                'dc:date': '2018-04-23T00:20:23.978564933', 'dc:creator':
                'Julien Voisin', 'meta:editing-duration': 'PT1M24S',
                'meta:editing-cycles': '1', 'meta:generator':
                'LibreOffice/5.4.6.2$Linux_X86_64 LibreOffice_project/40m0$Build-2'}},
            'expected_meta': {},
        }, {
            'name': 'odg',
            'parser': office.LibreOfficeParser,
            'meta': {'meta.xml': {'create_system': 'Weird', 'date_time':
                '2018-04-22 22:26:58', 'meta:initial-creator': 'Julien Voisin',
                'meta:creation-date': '2018-04-23T00:25:59.953271949',
                'dc:date': '2018-04-23T00:26:59.385838550', 'dc:creator':
                'Julien Voisin', 'meta:editing-duration': 'PT59S',
                'meta:editing-cycles': '1', 'meta:generator':
                'LibreOffice/5.4.6.2$Linux_X86_64 LibreOffice_project/40m0$Build-2'}},
            'expected_meta': {},
        }, {
            'name': 'txt',
            'parser': harmless.HarmlessParser,
            'meta': {},
            'expected_meta': {},
        },{
            'name': 'bmp',
            'parser': images.BMPParser,
            'meta': {'Comment': 'Created with GIMP'},
            'expected_meta': {},
        },{
            'name': 'gif',
            'parser': images.GIFParser,
            'meta': {'Comment': 'this is a test comment'},
            'expected_meta': {'TransparentColor': '5'},
        },{
            'name': 'css',
            'parser': web.CSSParser,
            'meta': {
                'harmful data': 'underline is cool',
                'version': '1.0',
                'author': 'jvoisin'
            },
            'expected_meta': {},
        },{
            'name': 'svg',
            'parser': images.SVGParser,
            'meta': {
                'WorkDescription': "This is a test svg image for mat2's testsuite",
            },
            'expected_meta': {
                'ImageSize': '128x128',
                'Megapixels': '0.016',
            },
        } ,{
            'name': 'ppm',
            'parser': images.PPMParser,
            'meta': {
                '1': '# A metadata',
            },
            'expected_meta': {},
        } ,{
            'name': 'avi',
            'ffmpeg': 1,
            'parser': video.AVIParser,
            'meta': {
                'Software': 'MEncoder SVN-r33148-4.0.1',
            },
            'expected_meta': {},
        } ,{
            'name': 'mp4',
            'ffmpeg': 1,
            'parser': video.MP4Parser,
            'meta': {
                'Encoder':  'HandBrake 0.9.4 2009112300',
            },
            'expected_meta': {
                'AverageBitrate': 465641,
                'BufferSize': 0,
                'ColorPrimaries': 'BT.709',
                'ColorProfiles': 'nclx',
                'ColorRepresentation': 'nclx 1 1 1',
                'CompatibleBrands': ['isom', 'iso2', 'avc1', 'mp41'],
                'CompressorID': 'avc1',
                'CompressorName': 'JVT/AVC Coding',
                'GraphicsMode': 'srcCopy',
                'HandlerDescription': 'SoundHandler',
                'HandlerType': 'Metadata',
                'HandlerVendorID': 'Apple',
                'MajorBrand': 'Base Media v1 [IS0 14496-12:2003]',
                'MatrixCoefficients': 'BT.709',
                'MaxBitrate': 465641,
                'MediaDataOffset': 48,
                'MediaDataSize': 379872,
                'MediaHeaderVersion': 0,
                'MediaLanguageCode': 'eng',
                'MinorVersion': '0.2.0',
                'MovieDataOffset': 48,
                'MovieHeaderVersion': 0,
                'NextTrackID': 3,
                'PreferredRate': 1,
                'Rotation': 0,
                'TimeScale': 1000,
                'TrackHeaderVersion': 0,
                'TrackID': 1,
                'TrackLayer': 0,
                'TransferCharacteristics': 'BT.709',
                'VideoFullRangeFlag': 'Limited',
            },
            'extra_expected_meta': {
                'VideoFullRangeFlag': 0,
                'TimeScale': 720000,
             }
        },{
            'name': 'wmv',
            'ffmpeg': 1,
            'parser': video.WMVParser,
            'meta': {
                'EncodingSettings': 'Lavf52.103.0',
            },
            'expected_meta': {},
        }
        ]

    def test_all_parametred(self):
        for case in self.data:
            with self.subTest(case=case):
                if 'ffmpeg' in case:
                    try:
                        video._get_ffmpeg_path()
                    except RuntimeError:
                        raise unittest.SkipTest

                print('[+] Testing %s' % case['name'])
                target = './tests/data/clean.' + case['name']
                shutil.copy('./tests/data/dirty.' + case['name'], target)
                p1 = case['parser'](target)

                for k, v in p1.get_meta().items():
                    if k not in case['meta']:
                        continue
                    if isinstance(v, dict):
                        for _k, _v in v.items():
                            if _k in case['meta'][k]:
                                self.assertEqual(_v, case['meta'][k][_k])
                    else:
                        self.assertEqual(v, case['meta'][k])

                p1.lightweight_cleaning = True
                self.assertTrue(p1.remove_all())

                p2 = case['parser'](p1.output_filename)
                meta = p2.get_meta()
                if meta:
                    for k, v in p2.get_meta().items():
                        self.assertIn(k, case['expected_meta'], '"%s" is not in "%s" (%s), with all of them being %s' % (k, case['expected_meta'], case['name'], p2.get_meta().items()))
                        if str(case['expected_meta'][k]) in str(v):
                            continue
                        if 'extra_expected_meta' in case and k in case['extra_expected_meta']:
                            if str(case['extra_expected_meta'][k]) in str(v):
                                continue
                        self.assertTrue(False, "got a different value (%s) than excepted (%s) for %s, with all of them being %s" % (str(v), meta, k, p2.get_meta().items()))
                self.assertTrue(p2.remove_all())

                os.remove(target)
                os.remove(p1.output_filename)
                os.remove(p2.output_filename)


    def test_heic(self):
        shutil.copy('./tests/data/dirty.heic', './tests/data/clean.heic')

        # HEIC can't be thoroughly cleaned, so it must refuse in normal mode.
        p = images.HEICParser('./tests/data/clean.heic')
        with self.assertRaises(RuntimeError):
            p.remove_all()

        # but lightweight cleaning is still supported.
        p.lightweight_cleaning = True
        self.assertTrue(p.remove_all())

        os.remove('./tests/data/clean.heic')
        os.remove('./tests/data/clean.cleaned.heic')


    def test_html(self):
        shutil.copy('./tests/data/dirty.html', './tests/data/clean.html')
        p = web.HTMLParser('./tests/data/clean.html')

        meta = p.get_meta()
        self.assertEqual(meta['author'], 'jvoisin')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = web.HTMLParser('./tests/data/clean.cleaned.html')
        self.assertEqual(p.get_meta(), {})
        self.assertTrue(p.remove_all())

        os.remove('./tests/data/clean.html')
        os.remove('./tests/data/clean.cleaned.html')
        os.remove('./tests/data/clean.cleaned.cleaned.html')

        if sys.version_info >= (3, 9):
            with open('./tests/data/clean.html', 'w') as f:
                f.write('<title><title><pouet/><meta/></title></title><test/>')
            with self.assertRaises(ValueError):
                p = web.HTMLParser('./tests/data/clean.html')
        else:
            with open('./tests/data/clean.html', 'w') as f:
                f.write('<title><title><pouet/><meta/></title></title><test/>')
            p = web.HTMLParser('./tests/data/clean.html')
            self.assertTrue(p.remove_all())
            with open('./tests/data/clean.cleaned.html', 'r') as f:
                self.assertEqual(f.read(), '<title></title><test/>')
            os.remove('./tests/data/clean.cleaned.html')
        os.remove('./tests/data/clean.html')

        with open('./tests/data/clean.html', 'w') as f:
            f.write('<test><title>Some<b>metadata</b><br/></title></test>')
        p = web.HTMLParser('./tests/data/clean.html')
        self.assertTrue(p.remove_all())
        with open('./tests/data/clean.cleaned.html', 'r') as f:
            self.assertEqual(f.read(), '<test><title></title></test>')
        os.remove('./tests/data/clean.html')
        os.remove('./tests/data/clean.cleaned.html')

        with open('./tests/data/clean.html', 'w') as f:
            f.write('<meta><meta/><!----><!-- test--></meta>')
        p = web.HTMLParser('./tests/data/clean.html')
        self.assertTrue(p.remove_all())
        with open('./tests/data/clean.cleaned.html', 'r') as f:
            self.assertEqual(f.read(), '')
        os.remove('./tests/data/clean.html')
        os.remove('./tests/data/clean.cleaned.html')

        # `<meta charset="utf-8">` without a self-closing slash is how every
        # non-XHTML HTML5 document spells it; it must not blow up mat2, nor
        # make it silently drop everything coming after it.
        with open('./tests/data/clean.html', 'w') as f:
            f.write('<html><head><meta charset="utf-8"></head>'
                    '<body>secret content</body></html>')
        p = web.HTMLParser('./tests/data/clean.html')
        self.assertTrue(p.remove_all())
        with open('./tests/data/clean.cleaned.html', 'r') as f:
            self.assertEqual(f.read(), '<html><head></head><body>secret content</body></html>')
        os.remove('./tests/data/clean.html')
        os.remove('./tests/data/clean.cleaned.html')

    def test_epub(self):
        shutil.copy('./tests/data/dirty.epub', './tests/data/clean.epub')
        p = epub.EPUBParser('./tests/data/clean.epub')

        meta = p.get_meta()
        self.assertEqual(meta['OEBPS/content.opf']['dc:source'], 'http://www.gutenberg.org/files/58820/58820-h/58820-h.htm')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = epub.EPUBParser('./tests/data/clean.cleaned.epub')
        meta = p.get_meta()
        self.assertIn('id="id"', meta['OEBPS/content.opf']['metadata'])
        self.assertIn('urn:uuid:00000000-0000-0000-0000-000000000000',
                  meta['OEBPS/content.opf']['metadata'])
        self.assertIn('<dc:language>und</dc:language>',
                  meta['OEBPS/content.opf']['metadata'])
        self.assertIn('<dc:title>Untitled</dc:title>',
                  meta['OEBPS/content.opf']['metadata'])

        self.assertTrue(p.remove_all())
        p3 = epub.EPUBParser('./tests/data/clean.cleaned.cleaned.epub')
        self.assertEqual(meta['OEBPS/content.opf']['metadata'],
                 p3.get_meta()['OEBPS/content.opf']['metadata'])

        os.remove('./tests/data/clean.epub')
        os.remove('./tests/data/clean.cleaned.epub')
        os.remove('./tests/data/clean.cleaned.cleaned.epub')

    def test_epub_preserves_unique_identifier_target(self):
        opf = ('<package xmlns="http://www.idpf.org/2007/opf" '
               'xmlns:dc="http://purl.org/dc/elements/1.1/" '
               'unique-identifier="BookId"><metadata>'
               '<dc:identifier id="BookId">secret</dc:identifier>'
               '</metadata></package>')
        parser = epub.EPUBParser('./tests/data/dirty.epub')
        with tempfile.NamedTemporaryFile(mode='w', suffix='.opf') as f:
            f.write(opf)
            f.flush()
            self.assertTrue(parser._EPUBParser__handle_contentopf(f.name))
            root = ET.parse(f.name).getroot()
            identifier = root.find('{http://www.idpf.org/2007/opf}metadata/'
                                  '{http://purl.org/dc/elements/1.1/}identifier')
            self.assertEqual(root.attrib['unique-identifier'], 'BookId')
            self.assertEqual(identifier.attrib['id'], 'BookId')
            self.assertEqual(identifier.text, epub.EPUBParser.sanitized_identifier)


class TestCleaningArchives(unittest.TestCase):
    def test_zip(self):
        with zipfile.ZipFile('./tests/data/dirty.zip', 'w') as zout:
            zout.write('./tests/data/dirty.flac',
                       compress_type = zipfile.ZIP_STORED)
            zout.write('./tests/data/dirty.docx',
                       compress_type = zipfile.ZIP_DEFLATED)
            zout.write('./tests/data/dirty.jpg',
                       compress_type = zipfile.ZIP_BZIP2)
            zout.write('./tests/data/dirty.txt',
                       compress_type = zipfile.ZIP_LZMA)
        p = archive.ZipParser('./tests/data/dirty.zip')
        meta = p.get_meta()
        self.assertEqual(meta['tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = archive.ZipParser('./tests/data/dirty.cleaned.zip')
        self.assertEqual(p.get_meta(), {})
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/dirty.zip') as zipin:
            members = {
                'tests/data/dirty.flac' : zipfile.ZIP_STORED,
                'tests/data/dirty.docx': zipfile.ZIP_DEFLATED,
                'tests/data/dirty.jpg' : zipfile.ZIP_BZIP2,
                'tests/data/dirty.txt' : zipfile.ZIP_LZMA,
            }
            for k, v in members.items():
                self.assertEqual(zipin.getinfo(k).compress_type, v)

        os.remove('./tests/data/dirty.zip')
        os.remove('./tests/data/dirty.cleaned.zip')
        os.remove('./tests/data/dirty.cleaned.cleaned.zip')

    def test_tar(self):
        with tarfile.TarFile.open('./tests/data/dirty.tar', 'w') as zout:
            zout.add('./tests/data/dirty.flac')
            zout.add('./tests/data/dirty.docx')
            zout.add('./tests/data/dirty.jpg')
        p = archive.TarParser('./tests/data/dirty.tar')
        meta = p.get_meta()
        self.assertEqual(meta['./tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = archive.TarParser('./tests/data/dirty.cleaned.tar')
        self.assertEqual(p.get_meta(), {})
        self.assertTrue(p.remove_all())

        tmp_dir = tempfile.mkdtemp()
        with tarfile.open('./tests/data/dirty.cleaned.tar') as zout:
            if sys.version_info < (3, 12):
                zout.extractall(path=tmp_dir)
            else:
                zout.extractall(path=tmp_dir, filter=None)
            zout.close()

        number_of_files = 0
        for root, _, fnames in os.walk(tmp_dir):
            for f in fnames:
                complete_path = os.path.join(root, f)
                p, _ = parser_factory.get_parser(complete_path)
                self.assertIsNotNone(p)
                self.assertEqual(p.get_meta(), {})
                number_of_files += 1
        self.assertEqual(number_of_files, 3)

        os.remove('./tests/data/dirty.tar')
        os.remove('./tests/data/dirty.cleaned.tar')
        os.remove('./tests/data/dirty.cleaned.cleaned.tar')

    def test_targz(self):
        with tarfile.TarFile.open('./tests/data/dirty.tar.gz', 'w:gz') as zout:
            zout.add('./tests/data/dirty.flac')
            zout.add('./tests/data/dirty.docx')
            zout.add('./tests/data/dirty.jpg')
        p = archive.TarParser('./tests/data/dirty.tar.gz')
        meta = p.get_meta()
        self.assertEqual(meta['./tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = archive.TarParser('./tests/data/dirty.cleaned.tar.gz')
        self.assertEqual(p.get_meta(), {})
        self.assertTrue(p.remove_all())

        tmp_dir = tempfile.mkdtemp()
        with tarfile.open('./tests/data/dirty.cleaned.tar.gz') as zout:
            if sys.version_info < (3, 12):
                zout.extractall(path=tmp_dir)
            else:
                zout.extractall(path=tmp_dir, filter=None)
            zout.close()

        number_of_files = 0
        for root, _, fnames in os.walk(tmp_dir):
            for f in fnames:
                complete_path = os.path.join(root, f)
                p, _ = parser_factory.get_parser(complete_path)
                self.assertIsNotNone(p)
                self.assertEqual(p.get_meta(), {})
                number_of_files += 1
        self.assertEqual(number_of_files, 3)

        os.remove('./tests/data/dirty.tar.gz')
        os.remove('./tests/data/dirty.cleaned.tar.gz')
        os.remove('./tests/data/dirty.cleaned.cleaned.tar.gz')

    def test_tarbz2(self):
        with tarfile.TarFile.open('./tests/data/dirty.tar.bz2', 'w:bz2') as zout:
            zout.add('./tests/data/dirty.flac')
            zout.add('./tests/data/dirty.docx')
            zout.add('./tests/data/dirty.jpg')
        p = archive.TarParser('./tests/data/dirty.tar.bz2')
        meta = p.get_meta()
        self.assertEqual(meta['./tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = archive.TarParser('./tests/data/dirty.cleaned.tar.bz2')
        self.assertEqual(p.get_meta(), {})
        self.assertTrue(p.remove_all())

        tmp_dir = tempfile.mkdtemp()
        with tarfile.open('./tests/data/dirty.cleaned.tar.bz2') as zout:
            if sys.version_info < (3, 12):
                zout.extractall(path=tmp_dir)
            else:
                zout.extractall(path=tmp_dir, filter=None)
            zout.close()

        number_of_files = 0
        for root, _, fnames in os.walk(tmp_dir):
            for f in fnames:
                complete_path = os.path.join(root, f)
                p, _ = parser_factory.get_parser(complete_path)
                self.assertIsNotNone(p)
                self.assertEqual(p.get_meta(), {})
                number_of_files += 1
        self.assertEqual(number_of_files, 3)

        os.remove('./tests/data/dirty.tar.bz2')
        os.remove('./tests/data/dirty.cleaned.tar.bz2')
        os.remove('./tests/data/dirty.cleaned.cleaned.tar.bz2')

    def test_tarxz(self):
        with tarfile.TarFile.open('./tests/data/dirty.tar.xz', 'w:xz') as zout:
            zout.add('./tests/data/dirty.flac')
            zout.add('./tests/data/dirty.docx')
            zout.add('./tests/data/dirty.jpg')
        p = archive.TarParser('./tests/data/dirty.tar.xz')
        meta = p.get_meta()
        self.assertEqual(meta['./tests/data/dirty.docx']['word/media/image1.png']['Comment'], 'This is a comment, be careful!')

        ret = p.remove_all()
        self.assertTrue(ret)

        p = archive.TarParser('./tests/data/dirty.cleaned.tar.xz')
        self.assertEqual(p.get_meta(), {})
        self.assertTrue(p.remove_all())

        tmp_dir = tempfile.mkdtemp()
        with tarfile.open('./tests/data/dirty.cleaned.tar.xz') as zout:
            if sys.version_info < (3, 12):
                zout.extractall(path=tmp_dir)
            else:
                zout.extractall(path=tmp_dir, filter=None)
            zout.close()

        number_of_files = 0
        for root, _, fnames in os.walk(tmp_dir):
            for f in fnames:
                complete_path = os.path.join(root, f)
                p, _ = parser_factory.get_parser(complete_path)
                self.assertIsNotNone(p)
                self.assertEqual(p.get_meta(), {})
                number_of_files += 1
        self.assertEqual(number_of_files, 3)

        os.remove('./tests/data/dirty.tar.xz')
        os.remove('./tests/data/dirty.cleaned.tar.xz')
        os.remove('./tests/data/dirty.cleaned.cleaned.tar.xz')


class TestXmlAttributeSorting(unittest.TestCase):
    """ OOXML schemas are sequences: the order of the elements carries meaning,
    only the order of the attributes doesn't. """

    def test_attributes_are_sorted(self):
        with tempfile.NamedTemporaryFile(suffix='.xml') as f:
            f.write(b'<r><e z="1" a="2" m="3"/></r>')
            f.flush()
            self.assertTrue(office._sort_xml_attributes(f.name))
            with open(f.name, 'rb') as g:
                self.assertIn(b'<e a="2" m="3" z="1"', g.read())

    def test_element_order_is_kept(self):
        with tempfile.NamedTemporaryFile(suffix='.xml') as f:
            f.write(b'<document><body><p/><tbl/><p/><sectPr/></body></document>')
            f.flush()
            self.assertTrue(office._sort_xml_attributes(f.name))
            with open(f.name, 'rb') as g:
                content = g.read()
            self.assertEqual(re.findall(rb'<(\w+)\s*/>', content),
                             [b'p', b'tbl', b'p', b'sectPr'])

    def test_pptx_slide_layout_is_preserved(self):
        # <p:cSld> is a sequence, <p:spTree> comes before <p:extLst>
        target = './tests/data/ordering.pptx'
        shutil.copy('./tests/data/narrated_powerpoint_presentation.pptx', target)
        p = office.MSOfficeParser(target)
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile(p.output_filename) as zipin:
            slide = zipin.read('ppt/slides/slide1.xml')
        self.assertEqual(re.findall(rb'<p:(spTree|extLst)[ />]', slide)[:2],
                         [b'spTree', b'extLst'])

        os.remove(target)
        os.remove(p.output_filename)


class TestComplexOfficeFiles(unittest.TestCase):
    def test_complex_pptx(self):
        target = './tests/data/clean.pptx'
        shutil.copy('./tests/data/narrated_powerpoint_presentation.pptx', target)
        p = office.MSOfficeParser(target)
        self.assertTrue(p.remove_all())

        os.remove(target)
        os.remove(p.output_filename)

    @staticmethod
    def _workbook_with_requires(extra=b''):
        return (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<workbook xmlns="http://schemas.openxmlformats.org/'
            b'spreadsheetml/2006/main" xmlns:r="http://schemas.'
            b'openxmlformats.org/officeDocument/2006/relationships" '
            b'xmlns:mc="http://schemas.openxmlformats.org/'
            b'markup-compatibility/2006" xmlns:x15="http://schemas.'
            b'microsoft.com/office/spreadsheetml/2010/11/main" '
            b'mc:Ignorable="x15">'
            b'<mc:AlternateContent><mc:Choice Requires="x15">'
            b'<x15ac:absPath url="C:\\Users\\alice\\Documents\\project\\" '
            b'xmlns:x15ac="http://schemas.microsoft.com/office/'
            b'spreadsheetml/2010/11/ac"/>'
            b'</mc:Choice></mc:AlternateContent>'
            b'<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>'
            + extra + b'</workbook>')

    @staticmethod
    def _copy_zip_replacing(source, target, replacements):
        with zipfile.ZipFile(source) as zin, \
                zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = replacements.get(item.filename)
                if data is None:
                    data = zin.read(item.filename)
                zout.writestr(item, data)

    def _assert_requires_namespace(self, content, root_name):
        self.assertIn(b'Requires="x15"', content)
        ET.fromstring(content)
        root_tag = re.search(rb'<(?![?!])[^>]+>', content).group(0)
        self.assertTrue(root_tag.startswith(b'<' + root_name))
        self.assertIn(
            b'xmlns:x15="http://schemas.microsoft.com/office/'
            b'spreadsheetml/2010/11/main"',
            root_tag)

    def test_xlsx_requires_attribute_keeps_namespace(self):
        # Excel writes an mc:Choice whose Requires="x15" prefix is only
        # referenced from that attribute value. ElementTree drops the
        # xmlns:x15 declaration while keeping Requires="x15", which makes
        # Excel reject the cleaned workbook.
        target = './tests/data/requires_prefix.xlsx'
        self.addCleanup(os.remove, target)
        self._copy_zip_replacing(
            './tests/data/dangling_rels.xlsx', target,
            {'xl/workbook.xml': self._workbook_with_requires()})

        p = office.MSOfficeParser(target)
        self.addCleanup(os.remove, p.output_filename)
        self.assertTrue(p.remove_all())
        with zipfile.ZipFile(p.output_filename) as zipin:
            cleaned = zipin.read('xl/workbook.xml')
        self._assert_requires_namespace(cleaned, b'workbook')

    def test_xlsx_requires_after_dead_rel_removal(self):
        # rId3 targets customXml/item1.xml, which mat2 omits, so removing the
        # dead r:id attribute rewrites workbook.xml before the final sort.
        target = './tests/data/requires_prefix_rels.xlsx'
        self.addCleanup(os.remove, target)
        extra = (b'<externalReferences>'
                 b'<externalReference r:id="rId3"/>'
                 b'</externalReferences>')
        self._copy_zip_replacing(
            './tests/data/dangling_rels.xlsx', target,
            {'xl/workbook.xml': self._workbook_with_requires(extra)})

        p = office.MSOfficeParser(target)
        self.addCleanup(os.remove, p.output_filename)
        self.assertTrue(p.remove_all())
        with zipfile.ZipFile(p.output_filename) as zipin:
            cleaned = zipin.read('xl/workbook.xml')
        self._assert_requires_namespace(cleaned, b'workbook')

    def test_docx_requires_after_word_rewrite(self):
        # word/ parts are re-serialised by __remove_rsid before the final sort,
        # which used to drop the declaration before it could be restored.
        target = './tests/data/requires_prefix.docx'
        self.addCleanup(os.remove, target)
        with zipfile.ZipFile('./tests/data/dirty.docx') as zipin:
            document = zipin.read('word/document.xml')
        mc_uri = b'markup-compatibility/2006'
        document = document.replace(
            b'xmlns:mc="http://schemas.openxmlformats.org/' + mc_uri + b'"',
            b'xmlns:mc="http://schemas.openxmlformats.org/' + mc_uri + b'" '
            b'xmlns:x15="http://schemas.microsoft.com/office/'
            b'spreadsheetml/2010/11/main"', 1)
        document = document.replace(
            b'mc:Ignorable="w14 wp14"', b'mc:Ignorable="w14 wp14 x15"', 1)
        document = document.replace(b'<w:body>', b'<w:body>' + b'<mc:AlternateContent>'
                                    b'<mc:Choice Requires="x15">'
                                    b'<x15ac:absPath url="C:\\Users\\alice\\'
                                    b'Documents\\project\\" '
                                    b'xmlns:x15ac="http://schemas.microsoft.com/'
                                    b'office/spreadsheetml/2010/11/ac"/>'
                                    b'</mc:Choice></mc:AlternateContent>', 1)
        self._copy_zip_replacing(
            './tests/data/dirty.docx', target, {'word/document.xml': document})

        p = office.MSOfficeParser(target)
        self.addCleanup(os.remove, p.output_filename)
        self.assertTrue(p.remove_all())
        with zipfile.ZipFile(p.output_filename) as zipin:
            cleaned = zipin.read('word/document.xml')
        self._assert_requires_namespace(cleaned, b'w:document')

class TextDocx(unittest.TestCase):
    def test_comment_xml_is_removed(self):
        with zipfile.ZipFile('./tests/data/comment.docx') as zipin:
            # Check if 'word/comments.xml' exists in the zip
            self.assertIn('word/comments.xml', zipin.namelist())

        shutil.copy('./tests/data/comment.docx', './tests/data/comment_clean.docx')
        p = office.MSOfficeParser('./tests/data/comment_clean.docx')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/comment_clean.cleaned.docx') as zipin:
            # Check if 'word/comments.xml' exists in the zip
            self.assertNotIn('word/comments.xml', zipin.namelist())

        os.remove('./tests/data/comment_clean.docx')
        os.remove('./tests/data/comment_clean.cleaned.docx')

    def test_comment_anchors_removed_from_non_document_parts(self):
        # Comment anchors can live in headers, footers, foot/endnotes too, not
        # only in word/document.xml. Inject a kept footnotes part carrying
        # anchors and make sure they get stripped there as well.
        src = './tests/data/comment.docx'
        work = './tests/data/comment_footnotes.docx'
        footnotes = (
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<w:footnotes xmlns:w="http://schemas.openxmlformats.org/'
            b'wordprocessingml/2006/main">'
            b'<w:footnote w:id="1"><w:p>'
            b'<w:commentRangeStart w:id="0"/>'
            b'<w:r><w:t>footnote text</w:t></w:r>'
            b'<w:commentRangeEnd w:id="0"/>'
            b'<w:r><w:commentReference w:id="0"/></w:r>'
            b'</w:p></w:footnote></w:footnotes>'
        )
        override = (
            b'<Override PartName="/word/footnotes.xml" '
            b'ContentType="application/vnd.openxmlformats-officedocument.'
            b'wordprocessingml.footnotes+xml"/>'
        )
        with zipfile.ZipFile(src) as zin:
            with zipfile.ZipFile(work, 'w') as zout:
                for name in zin.namelist():
                    data = zin.read(name)
                    if name == '[Content_Types].xml':
                        data = data.replace(b'</Types>', override + b'</Types>')
                    zout.writestr(name, data)
                zout.writestr('word/footnotes.xml', footnotes)

        self.addCleanup(os.remove, work)
        p = office.MSOfficeParser(work)
        self.addCleanup(os.remove, p.output_filename)
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile(p.output_filename) as zipin:
            # the part must be kept, not merely dropped from the archive
            self.assertIn('word/footnotes.xml', zipin.namelist())
            content = zipin.read('word/footnotes.xml')

        self.assertNotIn(b'commentReference', content)
        self.assertNotIn(b'commentRangeStart', content)
        self.assertNotIn(b'commentRangeEnd', content)
        # the footnote text itself must survive
        self.assertIn(b'footnote text', content)

    def test_xml_is_utf8(self):
        with zipfile.ZipFile('./tests/data/comment.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()

            # ensure encoding is utf-8
            r = b'encoding=(\'|\")UTF-8(\'|\")'
            match = re.search(r, content, re.IGNORECASE)
            self.assertIsNotNone(match)

        shutil.copy('./tests/data/comment.docx', './tests/data/comment_clean.docx')
        p = office.MSOfficeParser('./tests/data/comment_clean.docx')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/comment_clean.cleaned.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()

            # ensure encoding is still utf-8
            r = b'encoding=(\'|\")UTF-8(\'|\")'
            match = re.search(r, content, re.IGNORECASE)
            self.assertIsNotNone(match)

        os.remove('./tests/data/comment_clean.docx')
        os.remove('./tests/data/comment_clean.cleaned.docx')

    def test_comment_references_are_removed(self):
        with zipfile.ZipFile('./tests/data/comment.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()

            r = b'w:commentRangeStart'
            self.assertIn(r, content)
            r = b'w:commentRangeEnd'
            self.assertIn(r, content)
            r = b'w:commentReference'
            self.assertIn(r, content)

        shutil.copy('./tests/data/comment.docx', './tests/data/comment_clean.docx')
        p = office.MSOfficeParser('./tests/data/comment_clean.docx')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/comment_clean.cleaned.docx') as zipin:
            c = zipin.open('word/document.xml')
            content = c.read()

            r = b'w:commentRangeStart'
            self.assertNotIn(r, content)
            r = b'w:commentRangeEnd'
            self.assertNotIn(r, content)
            r = b'w:commentReference'
            self.assertNotIn(r, content)

        os.remove('./tests/data/comment_clean.docx')
        os.remove('./tests/data/comment_clean.cleaned.docx')

    def test_clean_document_xml_rels(self):
        with zipfile.ZipFile('./tests/data/comment.docx') as zipin:
            c = zipin.open('word/_rels/document.xml.rels')
            content = c.read()
            r = b'Target="comments.xml"'
            self.assertIn(r, content)

        shutil.copy('./tests/data/comment.docx', './tests/data/comment_clean.docx')
        p = office.MSOfficeParser('./tests/data/comment_clean.docx')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile('./tests/data/comment_clean.cleaned.docx') as zipin:
            c = zipin.open('word/_rels/document.xml.rels')
            content = c.read()
            r = b'Target="comments.xml"'
            self.assertNotIn(r, content)

        os.remove('./tests/data/comment_clean.docx')
        os.remove('./tests/data/comment_clean.cleaned.docx')



class TestDanglingRelationships(unittest.TestCase):
    """A relationship whose target isn't in the package makes the whole
    document unreadable, so cleaning must drop the relationship along with
    the part it points to."""

    @staticmethod
    def __dangling_relationships(path):
        import posixpath
        ns = '{http://schemas.openxmlformats.org/package/2006/relationships}'
        dangling = []
        with zipfile.ZipFile(path) as zipin:
            names = set(zipin.namelist())
            for rels in (n for n in names if n.endswith('.rels')):
                base = posixpath.dirname(posixpath.dirname(rels))
                for rel in ET.fromstring(zipin.read(rels)).iter(ns + 'Relationship'):
                    if rel.get('TargetMode') == 'External':
                        continue
                    target = rel.get('Target', '').split('#', 1)[0]
                    if not target:  # a link to a bookmark, not to a part
                        continue
                    if target.startswith('/'):
                        resolved = target[1:]
                    else:
                        resolved = posixpath.normpath(posixpath.join(base, target))
                    if resolved not in names:
                        dangling.append((rels, rel.get('Id'), target))
        return dangling

    def __clean(self, name):
        shutil.copy('./tests/data/%s' % name, './tests/data/clean_%s' % name)
        p = office.MSOfficeParser('./tests/data/clean_%s' % name)
        self.assertTrue(p.remove_all())
        return './tests/data/clean_%s' % name, p.output_filename

    def test_docx(self):
        # the fixture points at customXml with a `../` target and at
        # docProps/custom.xml from the package-root _rels/.rels
        self.assertEqual(self.__dangling_relationships('./tests/data/dangling_rels.docx'), [])

        source, cleaned = self.__clean('dangling_rels.docx')
        with zipfile.ZipFile(cleaned) as zipin:
            names = zipin.namelist()
        self.assertNotIn('customXml/item1.xml', names)
        self.assertNotIn('docProps/custom.xml', names)
        self.assertEqual(self.__dangling_relationships(cleaned), [])

        os.remove(source)
        os.remove(cleaned)

    def test_xlsx(self):
        self.assertEqual(self.__dangling_relationships('./tests/data/dangling_rels.xlsx'), [])

        source, cleaned = self.__clean('dangling_rels.xlsx')
        with zipfile.ZipFile(cleaned) as zipin:
            names = zipin.namelist()
            sheet = zipin.read('xl/worksheets/sheet1.xml')
        self.assertNotIn('customXml/item1.xml', names)
        self.assertNotIn('xl/printerSettings/printerSettings1.bin', names)
        self.assertEqual(self.__dangling_relationships(cleaned), [])
        # the sheet used to reference the printer settings by relationship id
        self.assertNotIn(b'r:id', sheet)

        os.remove(source)
        os.remove(cleaned)



class TestOdfManifest(unittest.TestCase):
    def test_odt(self):
        shutil.copy('./tests/data/dirty.odt', './tests/data/clean_manifest.odt')
        p = office.LibreOfficeParser('./tests/data/clean_manifest.odt')
        self.assertTrue(p.remove_all())

        with zipfile.ZipFile(p.output_filename) as zipin:
            manifest = zipin.read('META-INF/manifest.xml')
        # the entries of the removed files are gone, the others are still there
        self.assertNotIn(b'manifest:full-path="meta.xml"', manifest)
        self.assertNotIn(b'manifest:full-path="Thumbnails/thumbnail.png"', manifest)
        self.assertIn(b'manifest:full-path="content.xml"', manifest)
        # the namespace prefix is kept, instead of being rewritten as `ns0:`
        self.assertNotIn(b'ns0:', manifest)

        os.remove('./tests/data/clean_manifest.odt')
        os.remove(p.output_filename)
