"""Synthetic controls for scripts/producer-qualification/scala-font-attribution.py.

Every font, JAR and earlier record here is built by the test; no real font,
network or upstream file is read. Usage: scala-font-attribution-cases.py DIR
where DIR holds the module.
"""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

MODULE_DIR = Path(sys.argv.pop(1)).resolve()
spec = importlib.util.spec_from_file_location('scala_font_attribution', MODULE_DIR / 'scala-font-attribution.py')
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)
PREFIX = F.MEMBER_PREFIX


def sha(data):
    return hashlib.sha256(data).hexdigest()


def name_table(records):
    """records: [(platform, encoding, language, name_id, text)]"""
    storage = b''
    rows = b''
    for platform, encoding, language, name_id, text in records:
        raw = text.encode('utf-16-be') if platform in (0, 3) else text.encode('latin-1')
        rows += struct.pack('>HHHHHH', platform, encoding, language, name_id, len(raw), len(storage))
        storage += raw
    return struct.pack('>HHH', 0, len(records), 6 + len(rows)) + rows + storage


def head_table(marker):
    return struct.pack('>IIII', 0x00010000, marker, 0, 0x5F0F3CF5) + b'\0' * 38


def font_tables(family, style, license_strings=(), glyph=b'\x01\x02\x03', post=b'\x00\x03\x00\x00post137'):
    records = [(3, 1, 0x409, 1, family), (3, 1, 0x409, 2, style), (1, 0, 0, 5, 'Version 1.137'), (3, 1, 0x409, 6, 'ignored')]
    for name_id, text in license_strings:
        records.append((3, 1, 0x409, name_id, text))
    return {'head': head_table(137), 'name': name_table(records), 'glyf': glyph * 17, 'post': post}


class BitWriter(object):
    def __init__(self):
        self.bits = []

    def write(self, value, width):
        for shift in range(width - 1, -1, -1):
            self.bits.append((value >> shift) & 1)

    def bytes(self):
        padded = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(int(''.join(map(str, padded[i:i + 8])), 2) for i in range(0, len(padded), 8))


def huffman_write(coder, writer, symbol):
    leaf = node = coder.index[symbol]
    path = []
    while node != 1:
        parent = coder.up[node]
        path.append(1 if coder.right[parent] == node else 0)
        node = parent
    for bit in reversed(path):
        writer.write(bit, 1)
    coder.update(leaf)


def lzcomp_pack(data):
    """Literal, DUP2 and short copy items: enough to exercise every decode path."""
    writer = BitWriter()
    writer.write(0, 1)
    distances = F.AdaptiveHuffman(None, 8)
    lengths = F.AdaptiveHuffman(None, 8)
    writer.write(len(data), 24)
    ranges = 1
    while (1 << (3 * ranges)) < len(data):
        ranges += 1
    dup2 = 256 + 8 * ranges
    symbols = F.AdaptiveHuffman(None, dup2 + 3)
    items = {'literal': 0, 'dup2': 0, 'copy': 0}
    position = 0
    while position < len(data):
        found = None
        for length in (5, 4, 3):
            for start in range(max(0, position - 60), position - length + 1):
                if data[start:start + length] == data[position:position + length]:
                    found = (length, position - start - length + 1)
                    break
            if found:
                break
        if found:
            length, distance = found
            used = (max(1, (distance - 1).bit_length()) + 2) // 3
            huffman_write(symbols, writer, 256 + (used - 1) * 8 + (length - 2))
            for shift in range(used - 1, -1, -1):
                huffman_write(distances, writer, ((distance - 1) >> (3 * shift)) & 7)
            position += length
            items['copy'] += 1
        elif position >= 2 and data[position] == data[position - 2]:
            huffman_write(symbols, writer, dup2)
            position += 1
            items['dup2'] += 1
        else:
            huffman_write(symbols, writer, data[position])
            position += 1
            items['literal'] += 1
    return writer.bytes(), items


def ctf_block(tables, transformed=('glyf',)):
    tags = sorted(set(tables) | set(transformed))
    offset = 12 + 16 * len(tags)
    directory = b''
    body = b''
    for tag in tags:
        data = b'' if tag in transformed else tables[tag]
        directory += struct.pack('>4sIII', tag.encode('latin-1'), 0, offset + len(body) if data else 0, len(data))
        body += data
    return struct.pack('>IHHHH', 0x00010000, len(tags), 0, 0, 0) + directory + body


def mtx_container(block):
    first = 10 + len(block)
    return bytes((3,)) + (4096).to_bytes(3, 'big') + first.to_bytes(3, 'big') + first.to_bytes(3, 'big') + block


def mtx_font(tables, transformed=('glyf',)):
    return mtx_container(lzcomp_pack(ctf_block(tables, transformed))[0])


def build_sfnt(tables):
    tags = sorted(tables)
    offset = 12 + 16 * len(tags)
    directory = b''
    body = b''
    for tag in tags:
        data = tables[tag]
        directory += struct.pack('>4sIII', tag.encode('latin-1'), F.table_checksum(tag, data), offset + len(body), len(data))
        body += data + b'\0' * (-len(data) % 4)
    return struct.pack('>IHHHH', 0x00010000, len(tags), 0, 0, 0) + directory + body


def build_woff(tables, compress=True, length_delta=0, checksum_delta=0, original_delta=0, stored_tag=None):
    tags = sorted(tables)
    offset = 44 + 20 * len(tags)
    directory = b''
    body = b''
    for tag in tags:
        data = tables[tag]
        packed = zlib.compress(data) if compress and tag != stored_tag else data
        if len(packed) >= len(data):
            packed = data
        directory += struct.pack('>4sIIII', tag.encode('latin-1'), offset + len(body), len(packed), len(data) + original_delta, F.table_checksum(tag, data) + checksum_delta)
        body += packed + b'\0' * (-len(packed) % 4)
    total = 44 + len(directory) + len(body)
    sfnt_size = 12 + 16 * len(tags) + sum(len(v) + (-len(v) % 4) for v in tables.values())
    header = struct.pack('>4sIIHHIHHIIIII', b'wOFF', 0x00010000, total + length_delta, len(tags), 0, sfnt_size, 1, 0, 0, 0, 0, 0, 0)
    return header + directory + body


def build_eot(font, flags=0, version=0x00020001, names=('Synthetic', 'Bold', 'Version 1.137', 'Synthetic Bold'), magic=F.EOT_MAGIC, size_delta=0):
    fixed = struct.pack('<IIII', 0, len(font), version, flags) + b'\0' * 10 + b'\x01\x00' + struct.pack('<IHH', 700, 0, magic) + b'\0' * (16 + 8 + 4 + 16)
    assert len(fixed) == 80
    tail = b''
    for text in names:
        raw = text.encode('utf-16-le')
        tail += struct.pack('<HH', 0, len(raw)) + raw
    data = fixed + tail + font
    return struct.pack('<I', len(data) + size_delta) + data[4:]


LICENSE_APACHE = ((13, 'Licensed under the Apache License, Version 2.0'), (14, 'http://www.apache.org/licenses/LICENSE-2.0'))
LICENSE_OFL = ((14, 'http://scripts.sil.org/OFL'),)


class Fixture(object):
    """A synthetic repository, acquired input directory and built record."""

    def __init__(self, root, clean=False):
        self.root = Path(root)
        lato = build_sfnt(font_tables('Lato Hairline', 'Regular', LICENSE_OFL))
        lato_tables = F.parse_sfnt(lato)
        sans = build_sfnt(font_tables('Open Sans', 'Bold', LICENSE_APACHE))
        sans_web = build_sfnt(font_tables('Open Sans', 'Bold', LICENSE_APACHE, glyph=b'\x09\x08'))
        material = build_sfnt(font_tables('Material Icons', 'Regular'))
        material_near = dict(F.parse_sfnt(material), post=b'\x00\x03\x00\x00post' + (b'137' if clean else b'138'))
        sans_mtx = dict(F.parse_sfnt(sans), post=b'\x00\x03\x00\x00post138')
        code = build_sfnt(font_tables('Source Code Pro', 'Bold', LICENSE_OFL if clean else ((14, 'http://www.adobe.com/type/legal.html'),)))
        self.members = {
            'MaterialIcons-Regular.ttf': material,
            'lato-v11-latin-100.ttf': lato,
            'lato-v11-latin-100.woff': build_woff(lato_tables, stored_tag='head'),
            'lato-v11-latin-100.eot': build_eot(mtx_font(lato_tables), flags=F.EOT_FLAG_MTX, version=0x00020002),
            'MaterialIcons-Regular.eot': build_eot(mtx_font(material_near), flags=F.EOT_FLAG_MTX, version=0x00020002),
            'open-sans-v13-latin-400i.eot': build_eot(mtx_font(sans_mtx), flags=F.EOT_FLAG_MTX, version=0x00020002),
            'open-sans-v13-latin-700.ttf': sans,
            'open-sans-v13-latin-700.woff': build_woff(F.parse_sfnt(sans_web)),
            'open-sans-v13-latin-700.eot': build_eot(sans_web),
            'source-code-pro-v6-latin-700.woff': build_woff(F.parse_sfnt(code)),
        }
        jar = io.BytesIO()
        with zipfile.ZipFile(jar, 'w') as archive:
            archive.writestr('META-INF/MANIFEST.MF', 'Manifest-Version: 1.0\n')
            for name, body in sorted(self.members.items()):
                archive.writestr(PREFIX + name, body)
            archive.writestr(PREFIX + 'jquery.min.js', 'not a font')
        self.jar = jar.getvalue()
        compiler = {'artifact': 'scala-compiler-2.13.18.jar', 'bytes': len(self.jar), 'sha256': sha(self.jar)}
        evidence = self.root / 'repo/docs/measurements/artifact-identities-2026-10-21'
        evidence.mkdir(parents=True)
        self.repository = self.root / 'repo'
        material_record = {'compiler': {'artifact': compiler['artifact'], 'sha256': compiler['sha256']}, 'upstream': {'repository': 'https://example.invalid/material', 'commit': 'a' * 40},
                           'members': [{'sourcePath': 'iconfont/MaterialIcons-Regular.ttf', 'gitBlobSha1': F.git_blob(material), 'compilerMember': PREFIX + 'MaterialIcons-Regular.ttf', 'bytes': len(material), 'sha256': sha(material), 'exactPayloadMatch': True}]}
        remaining = sorted(PREFIX + n for n in self.members if n not in ('MaterialIcons-Regular.ttf', 'lato-v11-latin-100.ttf'))
        self.material = material
        primary_record = {'compiler': compiler, 'members': [{'primaryPayloadUrl': F.GSTATIC + 'lato/v11/synthetic137.ttf', 'compilerMember': PREFIX + 'lato-v11-latin-100.ttf', 'bytes': len(lato), 'sha256': sha(lato), 'exactPayloadMatch': True}],
                          'partition': {'compilerFontFiles': len(self.members), 'remainingMembers': remaining}}
        (evidence / 'scala-material-font-bindings.json').write_text(json.dumps(material_record))
        inventory = {'inputs': [{'artifact': 'scala-2.13.18.zip', 'bytes': 137, 'sha256': '8' * 64}, dict(compiler)],
                     'scalaCompilerResources': [{'member': PREFIX + 'index.js', 'bytes': 137, 'sha256': '9' * 64}] + [{'member': PREFIX + n, 'bytes': len(b), 'sha256': sha(b)} for n, b in sorted(self.members.items())]}
        (evidence / 'scala-component-inventory.json').write_text(json.dumps(inventory))
        self.inventory_path = evidence / 'scala-component-inventory.json'
        (evidence / 'scala-primary-font-payload-bindings.json').write_text(json.dumps(primary_record))
        self.notice_bodies = {'Open Sans': b'Synthetic Apache notice 137\n', 'Lato': b'Synthetic OFL notice for Lato 137\n', 'Source Code Pro': b'Synthetic OFL notice for Source 137\n'}
        self.payloads = [
            {'member': 'lato-v11-latin-100.ttf', 'url': F.GSTATIC + 'lato/v11/synthetic137.ttf', 'earlier': True},
            {'member': 'source-code-pro-v6-latin-700.woff', 'url': F.GSTATIC + 'sourcecodepro/v6/synthetic137.woff', 'earlier': False},
        ]
        self.upstream = [
            {'kind': 'font', 'member': 'open-sans-v13-latin-700.ttf', 'commit': 'b' * 40, 'path': 'apache/opensans/OpenSans-Bold.ttf', 'gitBlobSha1': F.git_blob(sans)},
        ] + [
            {'kind': 'notice', 'family': family, 'license': 'Apache-2.0' if family == 'Open Sans' else 'OFL-1.1', 'commit': 'c' * 40, 'path': family + '/LICENSE', 'gitBlobSha1': F.git_blob(body)}
            for family, body in sorted(self.notice_bodies.items())
        ]
        self.input = self.root / 'input'
        self.input.mkdir()
        (self.input / 'scala-compiler.jar').write_bytes(self.jar)
        entries = []
        for payload in self.payloads:
            body = self.members[payload['member']]
            (self.input / ('payload-' + sha(body))).write_bytes(body)
            entries.append({'url': payload['url'], 'bytes': len(body), 'sha256': sha(body)})
        entries.append({'url': 'https://example.invalid/unrelated137', 'bytes': 137, 'sha256': '5' * 64})
        (self.input / 'ACQUIRED.json').write_bytes(F.acquisition_receipt(entries))
        (self.input / ('upstream-' + F.git_blob(sans))).write_bytes(sans)
        for body in self.notice_bodies.values():
            (self.input / ('upstream-' + F.git_blob(body))).write_bytes(body)
        self.record_path = self.root / 'record.json'
        self.notices = self.root / 'record-notices'

    def build(self):
        saved = (F.PRIMARY_PAYLOADS, F.UPSTREAM_FILES)
        F.PRIMARY_PAYLOADS, F.UPSTREAM_FILES = self.payloads, self.upstream
        try:
            arguments = type('A', (), {'input': str(self.input), 'repository': str(self.repository), 'output': str(self.record_path), 'notices': str(self.notices), 'observed_at': '2026-12-03', 'receipt_sha256': 'd' * 64, 'collected': 137, 'composed': 649, 'responses': 49})()
            F.build(arguments)
        finally:
            F.PRIMARY_PAYLOADS, F.UPSTREAM_FILES = saved
        return json.loads(self.record_path.read_text())


class Parsers(unittest.TestCase):
    def setUp(self):
        self.tables = font_tables('Synthetic', 'Bold', LICENSE_APACHE)
        self.sfnt = build_sfnt(self.tables)

    def test_sfnt_tables_round_trip(self):
        self.assertEqual(F.parse_sfnt(self.sfnt), self.tables)

    def test_sfnt_checksum_mismatch_is_refused(self):
        broken = bytearray(self.sfnt)
        broken[-3] ^= 0x01
        with self.assertRaisesRegex(F.Refused, 'checksum differs'):
            F.parse_sfnt(bytes(broken))

    def test_sfnt_table_outside_the_font_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'outside the font'):
            F.parse_sfnt(self.sfnt[:-40])

    def test_woff_inflates_to_the_same_tables_including_a_stored_table(self):
        flavor, tables, blocks = F.parse_woff(build_woff(self.tables, stored_tag='name'))
        self.assertEqual((flavor, tables, blocks['metadataBytes']), (0x00010000, self.tables, 0))
        self.assertEqual(F.tables_digest(tables), F.tables_digest(F.parse_sfnt(self.sfnt)))

    def test_woff_table_checksum_mismatch_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'WOFF table checksum differs'):
            F.parse_woff(build_woff(self.tables, checksum_delta=1))

    def test_woff_length_field_mismatch_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'length field differs'):
            F.parse_woff(build_woff(self.tables, length_delta=4))

    def test_woff_table_that_inflates_short_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'does not inflate to its original length'):
            F.parse_woff(build_woff(self.tables, original_delta=3))

    def test_woff_compressed_longer_than_original_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'lengths invalid'):
            F.parse_woff(build_woff(self.tables, compress=False, original_delta=-1))

    def test_plain_eot_font_data_is_parsed(self):
        facts, tables, verbatim = F.parse_eot(build_eot(self.sfnt))
        self.assertEqual((tables, verbatim), (self.tables, None))
        self.assertEqual((facts['familyName'], facts['styleName'], facts['mtxCompressed']), ('Synthetic', 'Bold', False))

    def test_lzcomp_round_trip_covers_literal_dup2_and_copy_items(self):
        data = ctf_block(self.tables) + b'abab' * 9 + bytes(range(40)) * 3
        packed, items = lzcomp_pack(data)
        self.assertTrue(all(items.values()), items)
        self.assertEqual(F.lzcomp_unpack(packed, 3), data)

    def test_lzcomp_run_length_layer_expands_escapes(self):
        # Escape byte 0x7f, a literal escape (count 0) and a run of four 0x41.
        raw = b'\x7fA\x7f\x00B\x7f\x04\x41C'
        packed, _ = lzcomp_pack(raw)
        packed = bytes((packed[0] | 0x80,)) + packed[1:]
        self.assertEqual(F.lzcomp_unpack(packed, 3), b'A\x7fBAAAAC')

    def test_run_length_stream_ending_inside_an_escape_is_refused(self):
        packed, _ = lzcomp_pack(b'\x7fA\x7f')
        packed = bytes((packed[0] | 0x80,)) + packed[1:]
        with self.assertRaisesRegex(F.Refused, 'run-length stream ends inside an escape'):
            F.lzcomp_unpack(packed, 3)

    def test_mtx_block1_gives_verbatim_tables_and_never_a_complete_set(self):
        facts, tables, verbatim = F.parse_eot(build_eot(mtx_font(self.tables), flags=F.EOT_FLAG_MTX, version=0x00020002))
        self.assertIsNone(tables)
        self.assertEqual(verbatim, {k: v for k, v in self.tables.items() if k != 'glyf'})
        self.assertEqual((facts['mtx']['verbatimTableTags'], facts['mtx']['transformedTableTags']), (['head', 'name', 'post'], ['glyf']))
        row = F.analyse('lato-v11-latin-100.eot', build_eot(mtx_font(self.tables), flags=F.EOT_FLAG_MTX, version=0x00020002))
        self.assertIsNone(row['sfntTablesSHA256'])
        self.assertEqual(row['embeddedNames']['licenseURL'], ['http://www.apache.org/licenses/LICENSE-2.0'])

    def test_truncated_lzcomp_stream_is_refused(self):
        packed, _ = lzcomp_pack(ctf_block(self.tables))
        with self.assertRaisesRegex(F.Refused, 'LZCOMP stream ends early'):
            F.mtx_block1(mtx_container(packed[:len(packed) // 2]))

    def test_lzcomp_copy_longer_than_the_output_is_refused(self):
        writer = BitWriter()
        writer.write(0, 1)
        distances = F.AdaptiveHuffman(None, 8)
        writer.write(3, 24)
        symbols = F.AdaptiveHuffman(None, 256 + 8 + 3)
        huffman_write(symbols, writer, 256 + 3)
        huffman_write(distances, writer, 0)
        with self.assertRaisesRegex(F.Refused, 'LZCOMP copy out of bounds'):
            F.lzcomp_unpack(writer.bytes(), 3)

    def test_lzcomp_declared_output_above_the_bound_is_refused(self):
        packed, _ = lzcomp_pack(b'x' * 137)
        with self.assertRaisesRegex(F.Refused, 'LZCOMP output exceeds its bound'):
            F.lzcomp_unpack(packed, 3, limit=136)
        self.assertEqual(F.lzcomp_unpack(packed, 3, limit=137), b'x' * 137)

    def test_mtx_block_offsets_out_of_bounds_are_refused(self):
        font = mtx_font(self.tables)
        broken = font[:7] + (len(font) + 1).to_bytes(3, 'big') + font[10:]
        with self.assertRaisesRegex(F.Refused, 'MTX block offsets out of bounds'):
            F.mtx_block1(broken)

    def test_ctf_table_outside_block1_is_refused(self):
        block = bytearray(ctf_block(self.tables))
        struct.pack_into('>I', block, 12 + 16 * 1 + 12, 0xFFFF)
        font = mtx_container(lzcomp_pack(bytes(block))[0])
        with self.assertRaisesRegex(F.Refused, 'CTF table outside block 1'):
            F.mtx_block1(font)

    def test_xor_obfuscated_eot_font_data_is_not_parsed(self):
        facts, tables, verbatim = F.parse_eot(build_eot(bytes(b ^ 0x50 for b in self.sfnt), flags=F.EOT_FLAG_XOR))
        self.assertEqual((tables, verbatim), (None, None))
        self.assertTrue(facts['xorObfuscated'])

    def test_eot_magic_number_mismatch_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'magic number'):
            F.parse_eot(build_eot(self.sfnt, magic=0x504D))

    def test_eot_size_field_mismatch_is_refused(self):
        with self.assertRaisesRegex(F.Refused, 'size field differs'):
            F.parse_eot(build_eot(self.sfnt, size_delta=2))

    def test_name_records_read_windows_and_mac_strings_only_for_named_ids(self):
        names = F.name_records(self.tables)
        self.assertEqual(names['family'], ['Synthetic'])
        self.assertEqual(names['version'], ['Version 1.137'])
        self.assertEqual(names['licenseURL'], ['http://www.apache.org/licenses/LICENSE-2.0'])
        self.assertNotIn(6, names)
        self.assertEqual(set(names), {'family', 'subfamily', 'version', 'licenseDescription', 'licenseURL'})


class Classification(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.fixture = Fixture(self.temp.name)
        self.record = self.fixture.build()

    def tearDown(self):
        self.temp.cleanup()

    def state(self, name, record=None):
        return {r['member']: r for r in (record or self.record)['members']}[PREFIX + name]

    def check(self, record):
        return F.check(record, self.fixture.repository, self.fixture.notices, self.fixture.payloads, self.fixture.upstream)

    def test_built_states_are_exact(self):
        states = {r['member'][len(PREFIX):]: r['state'] for r in self.record['members']}
        self.assertEqual(states, {
            'MaterialIcons-Regular.eot': 'unbound',
            'open-sans-v13-latin-400i.eot': 'attributed-embedded-notice',
            'MaterialIcons-Regular.ttf': 'bound-exact-source',
            'lato-v11-latin-100.ttf': 'bound-primary-payload',
            'lato-v11-latin-100.woff': 'bound-derived-container',
            'lato-v11-latin-100.eot': 'bound-derived-container',
            'open-sans-v13-latin-700.ttf': 'bound-exact-source',
            'open-sans-v13-latin-700.woff': 'attributed-embedded-notice',
            'open-sans-v13-latin-700.eot': 'attributed-embedded-notice',
            'source-code-pro-v6-latin-700.woff': 'bound-primary-payload',
        })
        self.assertEqual(self.state('lato-v11-latin-100.eot')['binding'], {'source': 'mtx-block1-table-equality', 'boundMember': PREFIX + 'lato-v11-latin-100.ttf', 'comparedTables': ['head', 'name', 'post'], 'notComparedTables': ['glyf'], 'transformedTablesClaimed': False})
        self.assertEqual(self.record['partition']['mtxBlock1PartialBindings'], [PREFIX + 'lato-v11-latin-100.eot'])
        self.assertIn('MTX block 1 decoded', self.state('MaterialIcons-Regular.eot')['reason'])
        self.assertEqual(self.record['partition']['earlierRemainingCounts']['unbound'], 1)
        self.assertFalse(self.record['completeFontAttributionVerified'])
        self.assertEqual(self.record['noticeGaps']['embeddedReferenceDiffersFromRetainedNotice'], [PREFIX + 'source-code-pro-v6-latin-700.woff'])

    def test_committed_shape_passes_check(self):
        self.assertEqual(self.check(self.record)['members'], 10)

    def test_one_changed_table_byte_is_not_a_derived_container(self):
        # The web Open Sans tables differ from the exact source only in glyf:
        # the same family and license strings must not make them a binding.
        woff = self.state('open-sans-v13-latin-700.woff')
        ttf = self.state('open-sans-v13-latin-700.ttf')
        self.assertEqual(woff['embeddedNames'], ttf['embeddedNames'])
        self.assertNotEqual(woff['sfntTablesSHA256'], ttf['sfntTablesSHA256'])
        self.assertNotIn('binding', woff)

    def refused(self, mutate, message):
        record = copy.deepcopy(self.record)
        mutate(record)
        with self.assertRaisesRegex(F.Refused, message):
            self.check(record)

    def member(self, record, name):
        return {r['member']: r for r in record['members']}[PREFIX + name]

    def test_duplicate_classification_is_refused(self):
        self.refused(lambda r: r['members'].append(copy.deepcopy(r['members'][0])), 'more than once')

    def test_missing_member_is_refused(self):
        self.refused(lambda r: r['members'].pop(), 'differ from the earlier partition')

    def test_unknown_state_is_refused(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.eot').update(state='bound-by-name'), 'unknown state')

    def test_overclaimed_attribution_closure_is_refused(self):
        self.refused(lambda r: r.update(completeFontAttributionVerified=True), 'attribution closure overclaimed')

    def test_overclaimed_notice_closure_is_refused(self):
        self.refused(lambda r: r.update(completeNoticeClosureVerified=True), 'notice closure overclaimed')

    def test_gate_and_reproduction_flags_stay_false(self):
        self.refused(lambda r: r.update(gateAComplete=True), 'gateAComplete must stay false')
        self.refused(lambda r: r.update(fontGenerationReproduced=True), 'fontGenerationReproduced must stay false')
        self.refused(lambda r: r.update(conversionOrSubsettingReproduced=True), 'conversionOrSubsettingReproduced must stay false')

    def test_changed_notice_body_is_refused(self):
        path = self.fixture.notices / self.record['retainedNotices'][0]['file']
        path.write_bytes(path.read_bytes() + b'x')
        with self.assertRaisesRegex(F.Refused, 'notice bytes differ'):
            self.check(self.record)

    def test_missing_notice_file_is_refused(self):
        (self.fixture.notices / self.record['retainedNotices'][1]['file']).unlink()
        with self.assertRaisesRegex(F.Refused, 'retained notice missing'):
            self.check(self.record)

    def test_hosted_payload_digest_must_be_the_member(self):
        self.refused(lambda r: self.member(r, 'source-code-pro-v6-latin-700.woff')['binding'].update(sha256='e' * 64), 'hosted payload differs')
        self.refused(lambda r: self.member(r, 'source-code-pro-v6-latin-700.woff')['binding'].update(url='https://example.invalid/x.woff'), 'hosted payload differs')

    def test_derived_container_must_point_at_a_bound_member(self):
        def mutate(r):
            row = self.member(r, 'lato-v11-latin-100.woff')
            row['binding']['boundMember'] = PREFIX + 'open-sans-v13-latin-700.woff'
        self.refused(mutate, 'directly bound member')

    def test_derived_container_tables_must_match(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.woff')['binding'].update(sfntTablesSHA256='f' * 64), 'derived container tables differ')

    def test_table_set_digest_must_follow_the_table_digests(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.woff').update(sfntTablesSHA256='f' * 64), 'table digests differ from the table-set digest')

    def test_derived_container_of_the_same_format_is_refused(self):
        def mutate(r):
            row = self.member(r, 'lato-v11-latin-100.woff')
            target = self.member(r, 'source-code-pro-v6-latin-700.woff')
            target['sfntTablesSHA256'] = row['sfntTablesSHA256']
            row['binding']['boundMember'] = target['member']
        self.refused(mutate, 'bound member format')

    def test_mtx_member_cannot_claim_a_complete_table_set(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.eot').update(sfntTablesSHA256=self.member(r, 'lato-v11-latin-100.ttf')['sfntTablesSHA256']), 'complete table set claimed for MTX block 1')

    def test_mtx_near_miss_with_one_table_differing_is_not_bound(self):
        # Both decoded MTX members differ from a bound member only in post.
        material = self.state('MaterialIcons-Regular.eot')
        sans = self.state('open-sans-v13-latin-400i.eot')
        self.assertNotIn('binding', material)
        self.assertNotIn('binding', sans)
        self.assertEqual(sans['attribution']['embeddedLicenseStrings'], ['Licensed under the Apache License, Version 2.0', 'http://www.apache.org/licenses/LICENSE-2.0'])
        self.assertNotEqual(material['tableDigests']['post'], self.state('MaterialIcons-Regular.ttf')['tableDigests']['post'])
        self.assertEqual(material['tableDigests']['name'], self.state('MaterialIcons-Regular.ttf')['tableDigests']['name'])

    def test_mtx_binding_must_state_exactly_what_it_compares(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.eot')['binding'].update(comparedTables=['glyf', 'head', 'name', 'post']), 'does not state exactly')
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.eot')['binding'].update(transformedTablesClaimed=True), 'does not state exactly')

    def test_mtx_verbatim_table_must_equal_the_bound_member(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.eot')['tableDigests']['post'].__setitem__(1, '4' * 64), 'MTX verbatim table differs from the bound member')

    def test_mtx_table_set_must_equal_the_bound_member(self):
        def mutate(r):
            row = self.member(r, 'lato-v11-latin-100.eot')
            row['eot']['mtx']['transformedTableTags'] = ['glyf', 'loca']
            row['binding']['notComparedTables'] = ['glyf', 'loca']
        self.refused(mutate, 'MTX block 1 table set differs from the bound member')

    def test_ctf_transformed_table_counted_as_verbatim_is_refused(self):
        def mutate(r):
            row = self.member(r, 'lato-v11-latin-100.eot')
            row['eot']['mtx']['verbatimTableTags'] = ['glyf', 'head', 'name', 'post']
            row['tableDigests']['glyf'] = self.member(r, 'lato-v11-latin-100.ttf')['tableDigests']['glyf']
        self.refused(mutate, 'CTF-transformed table counted as verbatim')

    def test_mtx_member_without_license_string_cannot_be_attributed(self):
        def mutate(r):
            row = self.member(r, 'MaterialIcons-Regular.eot')
            row.update(state='attributed-embedded-notice', attribution={'family': 'Material Icons', 'embeddedLicenseStrings': ['http://scripts.sil.org/OFL'], 'retainedNotice': r['retainedNotices'][0]['file']})
            del row['reason']
        self.refused(mutate, 'no license string from the member itself')

    def test_undecoded_member_cannot_be_attributed(self):
        self.refused(lambda r: self.member(r, 'open-sans-v13-latin-700.woff').update(tableDigests=None, sfntTablesSHA256=None), 'undecoded member cannot be attributed')

    def test_xor_member_cannot_carry_tables(self):
        self.refused(lambda r: self.member(r, 'MaterialIcons-Regular.eot')['eot'].update(xorObfuscated=True), 'tables claimed for undecoded EOT data')

    def test_mtx_verbatim_tags_must_match_their_digests(self):
        self.refused(lambda r: self.member(r, 'MaterialIcons-Regular.eot')['tableDigests'].pop('post'), 'MTX verbatim tables differ from their digests')

    def test_partial_mtx_binding_list_must_match(self):
        self.refused(lambda r: r['partition'].update(mtxBlock1PartialBindings=[]), 'partial MTX binding list differs')

    def test_attribution_must_name_a_retained_notice(self):
        self.refused(lambda r: self.member(r, 'open-sans-v13-latin-700.woff')['attribution'].update(retainedNotice='0' * 64 + '.txt'), 'names no retained notice')

    def test_unbound_member_needs_a_reason(self):
        self.refused(lambda r: self.member(r, 'MaterialIcons-Regular.eot').update(reason=''), 'has no reason')

    def test_partition_counts_must_match(self):
        self.refused(lambda r: r['partition']['counts'].update(unbound=0), 'partition counts differ')
        self.refused(lambda r: r['partition']['earlierRemainingCounts'].update(unbound=0), 'earlier remaining counts differ')
        self.refused(lambda r: r['partition'].update(unboundMembers=[]), 'unbound list differs')

    def test_earlier_hosted_binding_must_be_carried_over(self):
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.ttf')['binding'].update(url=F.GSTATIC + 'lato/v11/other138.ttf'), 'earlier hosted binding not carried over')

    def test_earlier_exact_binding_must_be_carried_over(self):
        self.refused(lambda r: self.member(r, 'MaterialIcons-Regular.ttf')['binding'].update(source='this-record'), 'earlier exact binding not carried over')

    def test_exact_source_blob_must_be_the_member(self):
        self.refused(lambda r: self.member(r, 'MaterialIcons-Regular.ttf')['binding'].update(gitBlobSha1='1' * 40), 'exact source differs from the member')

    def test_other_compiler_is_refused(self):
        self.refused(lambda r: r['compiler'].update(sha256='2' * 64), 'another compiler JAR')

    def test_build_refuses_hosted_bindings_without_acquisition_evidence(self):
        (self.fixture.input / 'ACQUIRED.json').unlink()
        with self.assertRaisesRegex(F.Refused, 'acquisition receipt missing'):
            self.fixture.build()

    def test_build_refuses_a_hosted_url_that_was_not_acquired(self):
        entries = [e for e in json.loads((self.fixture.input / 'ACQUIRED.json').read_bytes()) if 'sourcecodepro' not in e['url']]
        (self.fixture.input / 'ACQUIRED.json').write_bytes(F.acquisition_receipt(entries))
        with self.assertRaisesRegex(F.Refused, 'hosted payload was not acquired'):
            self.fixture.build()

    def test_build_refuses_a_changed_or_missing_retained_payload(self):
        body = self.fixture.members['source-code-pro-v6-latin-700.woff']
        path = self.fixture.input / ('payload-' + sha(body))
        path.write_bytes(body[:-1] + bytes((body[-1] ^ 1,)))
        with self.assertRaisesRegex(F.Refused, 'retained hosted payload differs'):
            self.fixture.build()
        path.unlink()
        with self.assertRaisesRegex(F.Refused, 'retained hosted payload missing'):
            self.fixture.build()

    def test_build_refuses_a_reformatted_acquisition_receipt(self):
        path = self.fixture.input / 'ACQUIRED.json'
        path.write_text(json.dumps(json.loads(path.read_bytes())))
        with self.assertRaisesRegex(F.Refused, 'not in its canonical form'):
            self.fixture.build()

    def test_unrelated_acquisition_entry_is_a_valid_near_miss(self):
        self.assertIn('https://example.invalid/unrelated137', [e['url'] for e in self.record['acquisition']['entries']])
        self.assertEqual(self.state('source-code-pro-v6-latin-700.woff')['binding']['url'], F.GSTATIC + 'sourcecodepro/v6/synthetic137.woff')

    def test_acquisition_entries_must_match_the_bound_receipt(self):
        self.refused(lambda r: r['acquisition']['entries'][0].update(sha256='6' * 64), 'acquisition entries differ from the bound receipt')

    def test_hosted_binding_must_appear_in_the_acquisition(self):
        def mutate(r):
            entries = [e for e in r['acquisition']['entries'] if 'sourcecodepro' not in e['url']]
            raw = F.acquisition_receipt(entries)
            r['acquisition'].update(entries=entries, sha256=sha(raw), bytes=len(raw))
        self.refused(mutate, 'hosted payload was not acquired as the member')

    def test_declared_hosted_url_cannot_move(self):
        self.refused(lambda r: self.member(r, 'source-code-pro-v6-latin-700.woff')['binding'].update(url=F.GSTATIC + 'sourcecodepro/v6/other138.woff'), 'declared hosted payload binding missing or moved')

    def test_declared_source_commit_cannot_change(self):
        self.refused(lambda r: self.member(r, 'open-sans-v13-latin-700.ttf')['binding'].update(commit='0' * 40), 'exact source differs from its declared upstream file')
        self.refused(lambda r: self.member(r, 'open-sans-v13-latin-700.ttf')['binding'].update(path='apache/opensans/OpenSans-Italic.ttf'), 'exact source differs from its declared upstream file')

    def test_declared_source_binding_cannot_be_dropped(self):
        def mutate(r):
            row = self.member(r, 'open-sans-v13-latin-700.ttf')
            row.update(state='unbound', reason='dropped')
            del row['binding']
        self.refused(mutate, 'declared upstream source binding missing')

    def test_earlier_exact_source_tuple_cannot_change(self):
        self.refused(lambda r: self.member(r, 'MaterialIcons-Regular.ttf')['binding'].update(path='iconfont/Other.ttf'), 'earlier exact source tuple differs')

    def test_undeclared_this_record_binding_is_refused(self):
        def mutate(r):
            row = self.member(r, 'open-sans-v13-latin-700.woff')
            row.update(state='bound-exact-source', binding={'source': 'this-record', 'repository': F.GOOGLE_FONTS, 'commit': '7' * 40, 'path': 'apache/opensans/x.woff', 'gitBlobSha1': row['gitBlobSha1'], 'sha256': row['sha256']})
            del row['attribution']
        self.refused(mutate, 'binding names no declared source or payload')

    def test_binding_outside_the_earlier_records_is_refused(self):
        def mutate(r):
            row = self.member(r, 'open-sans-v13-latin-700.woff')
            row.update(state='bound-primary-payload', binding={'source': 'earlier-record', 'url': F.GSTATIC + 'opensans/v13/synthetic139.woff', 'bytes': row['bytes'], 'sha256': row['sha256']})
            del row['attribution']
        self.refused(mutate, 'binding names no earlier record entry')

    def test_retained_notice_license_must_be_known(self):
        # Even a declaration that agrees with the record cannot name a license
        # this checker has no reference URLs for.
        record = copy.deepcopy(self.record)
        record['retainedNotices'][0]['license'] = 'MIT'
        upstream = [dict(e, license='MIT') if e['kind'] == 'notice' and e['family'] == record['retainedNotices'][0]['family'] else e for e in self.fixture.upstream]
        with self.assertRaisesRegex(F.Refused, 'retained notice family or license invalid'):
            F.check(record, self.fixture.repository, self.fixture.notices, self.fixture.payloads, upstream)

    def test_member_identity_is_joined_to_the_component_inventory(self):
        self.refused(lambda r: self.member(r, 'open-sans-v13-latin-700.woff').update(bytes=0, sha256='0' * 64), 'member identity differs from the component inventory')
        self.refused(lambda r: self.member(r, 'lato-v11-latin-100.woff').update(bytes=self.member(r, 'lato-v11-latin-100.woff')['bytes'] + 1), 'member identity differs from the component inventory')

    def test_inventory_must_name_the_compiler_and_every_member(self):
        inventory = json.loads(self.fixture.inventory_path.read_text())
        rows = inventory['scalaCompilerResources']
        inventory['scalaCompilerResources'] = [x for x in rows if not x['member'].endswith('lato-v11-latin-100.eot')]
        self.fixture.inventory_path.write_text(json.dumps(inventory))
        with self.assertRaisesRegex(F.Refused, 'does not list every font member'):
            self.check(self.record)
        inventory['scalaCompilerResources'] = rows + [rows[-1]]
        self.fixture.inventory_path.write_text(json.dumps(inventory))
        with self.assertRaisesRegex(F.Refused, 'lists a font member twice'):
            self.check(self.record)
        inventory['scalaCompilerResources'] = rows
        inventory['inputs'][1]['sha256'] = '2' * 64
        self.fixture.inventory_path.write_text(json.dumps(inventory))
        with self.assertRaisesRegex(F.Refused, 'component inventory names another compiler JAR'):
            self.check(self.record)

    def test_inventory_entries_for_other_resources_are_a_valid_near_miss(self):
        self.assertIn(PREFIX + 'index.js', [x['member'] for x in json.loads(self.fixture.inventory_path.read_text())['scalaCompilerResources']])
        self.assertEqual(self.check(self.record)['members'], 10)

    def test_retained_notices_must_be_the_declared_upstream_notices(self):
        def zero(r):
            notice = [n for n in r['retainedNotices'] if n['family'] == 'Open Sans'][0]
            notice['commit'] = '0' * 40
        self.refused(zero, 'retained notices differ from the declared upstream notices')
        self.refused(lambda r: [n for n in r['retainedNotices'] if n['family'] == 'Lato'][0].update(path='ofl/lato/OTHER.txt'), 'retained notices differ from the declared upstream notices')
        self.refused(lambda r: r['retainedNotices'].pop(), 'retained notices differ from the declared upstream notices')

    def test_attribution_must_use_its_family_notice(self):
        def other(r):
            lato = [n for n in r['retainedNotices'] if n['family'] == 'Lato'][0]
            self.member(r, 'open-sans-v13-latin-700.woff')['attribution']['retainedNotice'] = lato['file']
        self.refused(other, 'attribution names another family notice')

    def test_unavailable_comparison_keeps_notice_closure_open(self):
        def drop(r):
            for row in r['members']:
                if row['member'].endswith('source-code-pro-v6-latin-700.woff'):
                    row['embeddedNames'] = None
                    row['noticeCoverage'].update(embeddedLicenseURLs=None, embeddedReferenceMatchesNotice=None)
            r['noticeGaps']['embeddedReferenceDiffersFromRetainedNotice'] = []
            r['completeNoticeClosureVerified'] = True
        self.refused(drop, 'unavailable notice comparisons differ from the recomputed list')

        def listed(r):
            drop(r)
            r['noticeGaps']['embeddedReferenceUnavailable'] = [PREFIX + 'source-code-pro-v6-latin-700.woff']
        self.refused(listed, 'notice closure overclaimed or understated')

    def test_listed_unavailable_comparison_with_closure_false_is_a_valid_near_miss(self):
        record = copy.deepcopy(self.record)
        for row in record['members']:
            if row['member'].endswith('source-code-pro-v6-latin-700.woff'):
                row['embeddedNames'] = None
                row['noticeCoverage'].update(embeddedLicenseURLs=None, embeddedReferenceMatchesNotice=None)
        record['noticeGaps']['embeddedReferenceDiffersFromRetainedNotice'] = []
        record['noticeGaps']['embeddedReferenceUnavailable'] = [PREFIX + 'source-code-pro-v6-latin-700.woff']
        self.assertEqual(self.check(record)['members'], 10)
        self.assertFalse(record['completeNoticeClosureVerified'])

    def test_notice_gaps_are_recomputed(self):
        def mutate(r):
            r['noticeGaps']['embeddedReferenceDiffersFromRetainedNotice'] = []
            r['completeNoticeClosureVerified'] = True
        self.refused(mutate, 'notice gaps differ from the recomputed comparison')
        self.refused(lambda r: self.member(r, 'source-code-pro-v6-latin-700.woff')['noticeCoverage'].update(embeddedReferenceMatchesNotice=True), 'notice reference comparison differs')
        self.refused(lambda r: self.member(r, 'source-code-pro-v6-latin-700.woff')['noticeCoverage'].update(embeddedLicenseURLs=['http://scripts.sil.org/OFL']), 'notice coverage differs from the member')

    def test_clean_fixture_closes_notices_and_refuses_understatement(self):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(temp, clean=True)
            record = fixture.build()
            self.assertEqual(record['partition']['unboundMembers'], [])
            self.assertEqual(record['noticeGaps']['embeddedReferenceDiffersFromRetainedNotice'], [])
            self.assertTrue(record['completeNoticeClosureVerified'])
            F.check(record, fixture.repository, fixture.notices, fixture.payloads, fixture.upstream)
            record['completeNoticeClosureVerified'] = False
            with self.assertRaisesRegex(F.Refused, 'notice closure overclaimed or understated'):
                F.check(record, fixture.repository, fixture.notices, fixture.payloads, fixture.upstream)
            # With nothing unbound and no mismatch, an unavailable comparison
            # alone must keep closure open.
            for row in record['members']:
                if row['member'].endswith('source-code-pro-v6-latin-700.woff'):
                    row['embeddedNames'] = None
                    row['noticeCoverage'].update(embeddedLicenseURLs=None, embeddedReferenceMatchesNotice=None)
            record['noticeGaps']['embeddedReferenceUnavailable'] = [PREFIX + 'source-code-pro-v6-latin-700.woff']
            F.check(record, fixture.repository, fixture.notices, fixture.payloads, fixture.upstream)
            record['completeNoticeClosureVerified'] = True
            with self.assertRaisesRegex(F.Refused, 'notice closure overclaimed or understated'):
                F.check(record, fixture.repository, fixture.notices, fixture.payloads, fixture.upstream)

    def test_build_refuses_a_jar_that_differs_from_the_earlier_pin(self):
        (self.fixture.input / 'scala-compiler.jar').write_bytes(self.fixture.jar + b'\0')
        with self.assertRaisesRegex(F.Refused, 'compiler JAR differs'):
            self.fixture.build()


class CommandLine(unittest.TestCase):
    def run_module(self, *args):
        return subprocess.run([sys.executable, '-I', '-S', '-B', str(MODULE_DIR / 'scala-font-attribution.py'), *args], capture_output=True, text=True, timeout=60)

    def test_acquire_needs_operator_trust(self):
        result = self.run_module('acquire', '--output', '/nonexistent/fonts', '--repository', '/nonexistent')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--operator-trust-execution', result.stderr)

    def test_check_record_uses_the_pinned_tuples_and_refuses_overclaims(self):
        with tempfile.TemporaryDirectory() as temp:
            fixture = Fixture(temp)
            record = fixture.build()
            self.assertEqual(F.check(record, fixture.repository, fixture.notices, fixture.payloads, fixture.upstream)['unbound'], 1)
            # The command line compares with the module's own pinned upstream
            # files, which the synthetic Open Sans binding is not.
            pinned = self.run_module('check-record', str(fixture.record_path), '--repository', str(fixture.repository))
            self.assertEqual(pinned.returncode, 1)
            self.assertIn('refused: exact source differs from its declared upstream file', pinned.stderr)
            record['gateAComplete'] = True
            fixture.record_path.write_text(json.dumps(record))
            with self.assertRaisesRegex(F.Refused, 'gateAComplete must stay false'):
                F.check(record, fixture.repository, fixture.notices, fixture.payloads, fixture.upstream)


if __name__ == '__main__':
    unittest.main(verbosity=1)
