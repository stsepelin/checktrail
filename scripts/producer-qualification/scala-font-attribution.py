"""Font binding and attribution evidence for the Scala 2.13.18 compiler (J6, A09).

Three subcommands:

* ``check-record RECORD --repository ROOT`` is data-only. It re-checks the
  committed record against itself, against the two earlier font records it
  extends and against the retained notice files.
* ``acquire`` downloads the compiler JAR, the exact hosted font payloads named
  in ``PRIMARY_PAYLOADS`` and the upstream source files named in
  ``UPSTREAM_FILES``. Every body is checked against its pin before it is kept.
* ``build`` reads the acquired files as data and writes the record and the
  retained notice bodies.

``acquire`` needs ``--operator-trust-execution``. Nothing here renders,
converts, subsets or otherwise executes a font, a generator or project code:
font containers are parsed as bytes. MicroType Express (MTX) compressed EOT
font data is decoded only as far as MTX block 1 with the LZCOMP algorithm of
the W3C MicroType Express submission (ported from libeot's reference decoder).
Block 1 holds every table verbatim except the CTF-transformed glyf, loca, cvt,
hdmx and VDMX, so only the verbatim tables and the name records are compared;
the transformed tables are never claimed.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import sys
import urllib.request
import zipfile
import zlib

SCHEMA_VERSION = 1
PROFILE = 'scala-2.13.18-compiler-font-attribution-v1'
MEMBER_PREFIX = 'scala/tools/nsc/doc/html/resource/lib/'
FONT_EXTENSIONS = ('eot', 'ttf', 'woff')
JAR_URL = 'https://repo1.maven.org/maven2/org/scala-lang/scala-compiler/2.13.18/scala-compiler-2.13.18.jar'
INVENTORY_RECORD = 'docs/measurements/artifact-identities-2026-10-21/scala-component-inventory.json'
EARLIER_RECORDS = {
    'material': 'docs/measurements/artifact-identities-2026-10-21/scala-material-font-bindings.json',
    'primary': 'docs/measurements/artifact-identities-2026-10-21/scala-primary-font-payload-bindings.json',
}
STATES = ('bound-exact-source', 'bound-primary-payload', 'bound-derived-container', 'attributed-embedded-notice', 'unbound')
BINDING_STATES = ('bound-exact-source', 'bound-primary-payload')
EOT_FLAG_SUBSET = 0x1
EOT_FLAG_MTX = 0x4
EOT_FLAG_XOR = 0x10000000
EOT_MAGIC = 0x504C
NAME_IDS = {0: 'copyright', 1: 'family', 2: 'subfamily', 5: 'version', 7: 'trademark', 8: 'manufacturer', 9: 'designer', 13: 'licenseDescription', 14: 'licenseURL'}
LICENSE_NAME_IDS = (13, 14)
LIMITS = {'jar': 32 * 1024 * 1024, 'font': 1024 * 1024, 'notice': 256 * 1024, 'tables': 64, 'names': 1024, 'mtxBlock': 4 * 1024 * 1024}
CTF_TRANSFORMED = ('VDMX', 'cvt ', 'glyf', 'hdmx', 'loca')
LZCOMP_PRELOAD = 2 * 32 * 96 + 4 * 256
LZCOMP_MAX_2BYTE_DIST = 512
GSTATIC = 'https://fonts.gstatic.com/s/'
GOOGLE_FONTS = 'https://github.com/google/fonts'
OPEN_SANS_COMMIT = '4e24bf1805f1526cd1ce3e39447d5f8e6f1f6b67'
LATO_SCP_COMMIT = '90abd17b4f97671435798b6147b698aa9087612f'

# Exact hosted payloads. The first five are the earlier record's; the last
# three were located for this record. URLs are locators; the digest binds.
PRIMARY_PAYLOADS = [
    {'member': 'lato-v11-latin-regular.ttf', 'url': GSTATIC + 'lato/v11/v0SdcGFAl2aezM9Vq_aFTQ.ttf', 'earlier': True},
    {'member': 'lato-v11-latin-100.ttf', 'url': GSTATIC + 'lato/v11/zJY4gsxBiSo5L7tNutxFNg.ttf', 'earlier': True},
    {'member': 'open-sans-v13-latin-regular.ttf', 'url': GSTATIC + 'opensans/v13/cJZKeOuBrn4kERxqtaUH3aCWcynf_cDxXwCLxiixG1c.ttf', 'earlier': True},
    {'member': 'source-code-pro-v6-latin-700.woff', 'url': GSTATIC + 'sourcecodepro/v6/leqv3v-yTsJNC7nFznSMqVkQc6VGVFSmCnC_l7QZG60.woff', 'earlier': True},
    {'member': 'source-code-pro-v6-latin-regular.ttf', 'url': GSTATIC + 'sourcecodepro/v6/mrl8jkM18OlOQN8JLgasD9zbP97U9sKh0jjxbPbfOKg.ttf', 'earlier': True},
    {'member': 'open-sans-v13-latin-regular.eot', 'url': GSTATIC + 'opensans/v13/cJZKeOuBrn4kERxqtaUH3fY6323mHUZFJMgTvxaG2iE.eot', 'earlier': False},
    {'member': 'open-sans-v13-latin-regular.woff', 'url': GSTATIC + 'opensans/v13/cJZKeOuBrn4kERxqtaUH3T8E0i7KZn-EPnyo3HZu7kw.woff', 'earlier': False},
    {'member': 'source-code-pro-v6-latin-regular.woff', 'url': GSTATIC + 'sourcecodepro/v6/mrl8jkM18OlOQN8JLgasDxM0YzuT7MdOe03otPbuUS0.woff', 'earlier': False},
]

# Upstream google/fonts files. A font entry binds a member exactly; a notice
# entry is retained and attributed to the families it names.
UPSTREAM_FILES = [
    {'kind': 'font', 'member': 'open-sans-v13-latin-400i.ttf', 'commit': OPEN_SANS_COMMIT, 'path': 'apache/opensans/OpenSans-Italic.ttf', 'gitBlobSha1': 'e6c541417348e930324056bb998a4ec4da37650c'},
    {'kind': 'font', 'member': 'open-sans-v13-latin-700.ttf', 'commit': OPEN_SANS_COMMIT, 'path': 'apache/opensans/OpenSans-Bold.ttf', 'gitBlobSha1': '7b529456032abf9132194ddaac62d2d163247c38'},
    {'kind': 'font', 'member': 'open-sans-v13-latin-700i.ttf', 'commit': OPEN_SANS_COMMIT, 'path': 'apache/opensans/OpenSans-BoldItalic.ttf', 'gitBlobSha1': 'a670e14265a806cffbc66ea3be0083e14369fffa'},
    {'kind': 'notice', 'family': 'Open Sans', 'license': 'Apache-2.0', 'commit': OPEN_SANS_COMMIT, 'path': 'apache/opensans/LICENSE.txt', 'gitBlobSha1': '75b52484ea471f882c29e02693b4f02dba175b5e'},
    {'kind': 'notice', 'family': 'Lato', 'license': 'OFL-1.1', 'commit': LATO_SCP_COMMIT, 'path': 'ofl/lato/OFL.txt', 'gitBlobSha1': '98383e3d835a5c5aea988a74b569193a30dcbcec'},
    {'kind': 'notice', 'family': 'Source Code Pro', 'license': 'OFL-1.1', 'commit': LATO_SCP_COMMIT, 'path': 'ofl/sourcecodepro/OFL.txt', 'gitBlobSha1': 'd154618a7d0ca5a850c562e04f634ab2d218ee92'},
]
FAMILY_OF_MEMBER = (('lato-', 'Lato'), ('open-sans-', 'Open Sans'), ('source-code-pro-', 'Source Code Pro'), ('MaterialIcons-', 'Material Icons'))
# The license URL each family's notice is expected to be referenced by. A
# member whose own name table points elsewhere is recorded as differing.
FAMILY_LICENSE_URLS = {
    'Apache-2.0': ('http://www.apache.org/licenses/LICENSE-2.0',),
    'OFL-1.1': ('http://scripts.sil.org/OFL',),
}


class Refused(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Refused(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def sfnt_checksum(data):
    padded = data + b'\0' * (-len(data) % 4)
    return sum(struct.unpack('>%dI' % (len(padded) // 4), padded)) & 0xFFFFFFFF


def table_checksum(tag, data):
    if tag == 'head' and len(data) >= 12:
        data = data[:8] + b'\0\0\0\0' + data[12:]
    return sfnt_checksum(data)


def parse_sfnt(data):
    """Return {tag: bytes}; every record must lie inside the font and match its checksum."""
    require(len(data) >= 12, 'sfnt header truncated')
    version, count = struct.unpack('>IH', data[:6])
    require(version in (0x00010000, 0x4F54544F, 0x74727565), 'unknown sfnt version')
    require(0 < count <= LIMITS['tables'], 'sfnt table count out of bounds')
    require(len(data) >= 12 + 16 * count, 'sfnt table directory truncated')
    tables = {}
    for index in range(count):
        raw_tag, checksum, offset, length = struct.unpack('>4sIII', data[12 + 16 * index:28 + 16 * index])
        tag = raw_tag.decode('latin-1')
        require(tag not in tables, 'duplicate sfnt table ' + tag)
        require(offset + length <= len(data), 'sfnt table outside the font: ' + tag)
        body = data[offset:offset + length]
        require(table_checksum(tag, body) == checksum, 'sfnt table checksum differs: ' + tag)
        tables[tag] = body
    return tables


def parse_woff(data):
    """Return (flavor, {tag: decompressed bytes}) for a WOFF 1.0 file."""
    require(len(data) >= 44 and data[:4] == b'wOFF', 'not a WOFF 1.0 file')
    (_, flavor, length, count, reserved, total_sfnt, _, _, meta_offset, meta_length, _, private_offset, private_length) = struct.unpack('>4sIIHHIHHIIIII', data[:44])
    require(length == len(data), 'WOFF length field differs from the file')
    require(reserved == 0, 'WOFF reserved field is not zero')
    require(0 < count <= LIMITS['tables'] and len(data) >= 44 + 20 * count, 'WOFF table directory out of bounds')
    for offset, size in ((meta_offset, meta_length), (private_offset, private_length)):
        require(offset + size <= len(data), 'WOFF metadata or private block outside the file')
    tables = {}
    for index in range(count):
        raw_tag, offset, compressed, original, checksum = struct.unpack('>4sIIII', data[44 + 20 * index:64 + 20 * index])
        tag = raw_tag.decode('latin-1')
        require(tag not in tables, 'duplicate WOFF table ' + tag)
        require(offset + compressed <= len(data), 'WOFF table outside the file: ' + tag)
        require(compressed <= original <= LIMITS['font'], 'WOFF table lengths invalid: ' + tag)
        body = data[offset:offset + compressed]
        if compressed < original:
            inflater = zlib.decompressobj()
            body = inflater.decompress(body, original + 1)
            require(inflater.eof and not inflater.unconsumed_tail and len(body) == original, 'WOFF table does not inflate to its original length: ' + tag)
        require(table_checksum(tag, body) == checksum, 'WOFF table checksum differs: ' + tag)
        tables[tag] = body
    require(total_sfnt >= 12 + 16 * count + sum(len(v) for v in tables.values()), 'WOFF totalSfntSize too small')
    return flavor, tables, {'metadataBytes': meta_length, 'privateBytes': private_length}


def utf16le(data):
    require(len(data) % 2 == 0, 'EOT name length is odd')
    return data.decode('utf-16-le')


class LZBits(object):
    def __init__(self, data):
        self.data = data
        self.index = 0
        self.count = 0
        self.buffer = 0

    def bit(self):
        if self.count == 0:
            require(self.index < len(self.data), 'LZCOMP stream ends early')
            self.buffer = self.data[self.index]
            self.index += 1
            self.count = 8
        self.count -= 1
        return (self.buffer >> self.count) & 1

    def value(self, width):
        result = 0
        for _ in range(width):
            result = (result << 1) | self.bit()
        return result


class AdaptiveHuffman(object):
    """The MTX adaptive Huffman coder over symbols [0, size)."""

    def __init__(self, bits, size):
        self.bits = bits
        count = 2 * size
        self.up = [i // 2 for i in range(count)]
        self.weight = [0, 0] + [1] * (count - 2)
        self.left = [2 * i if 0 < i < size else -1 for i in range(count)]
        self.right = [2 * i + 1 if 0 < i < size else -1 for i in range(count)]
        self.code = [-1] * size + list(range(size))
        self.index = [size + i for i in range(size)]
        for node in range(size - 1, 0, -1):
            self.weight[node] = self.weight[self.left[node]] + self.weight[self.right[node]]
        if 256 < size < 512:
            self.update(self.index[256])
            self.update(self.index[257])
            for _ in range(12):
                self.update(self.index[size - 3])
            for _ in range(6):
                self.update(self.index[size - 2])
        else:
            for _ in range(2):
                for symbol in range(size):
                    self.update(self.index[symbol])

    def swap(self, a, b):
        up_a, up_b = self.up[a], self.up[b]
        for array in (self.weight, self.left, self.right, self.code):
            array[a], array[b] = array[b], array[a]
        self.up[a], self.up[b] = up_a, up_b
        for node in (a, b):
            if self.code[node] < 0:
                self.up[self.left[node]] = node
                self.up[self.right[node]] = node
            else:
                self.index[self.code[node]] = node

    def update(self, node):
        weight = self.weight
        while node != 1:
            value = weight[node]
            other = node - 1
            if weight[other] == value:
                while weight[other] == value:
                    other -= 1
                other += 1
                if other > 1:
                    self.swap(node, other)
                    node = other
            weight[node] = value + 1
            node = self.up[node]
        weight[1] += 1

    def read(self):
        node = 1
        while True:
            node = self.right[node] if self.bits.bit() else self.left[node]
            symbol = self.code[node]
            if symbol >= 0:
                break
        self.update(node)
        return symbol


def lzcomp_unpack(data, version, limit=None):
    """Decode one LZCOMP block; every copy and length is bounded before use."""
    limit = LIMITS['mtxBlock'] if limit is None else limit
    bits = LZBits(data)
    run_length = False if version == 1 else bool(bits.bit())
    distances = AdaptiveHuffman(bits, 8)
    lengths = AdaptiveHuffman(bits, 8)
    out_length = bits.value(24)
    require(out_length <= limit, 'LZCOMP output exceeds its bound')
    ranges = 1
    while (1 << (3 * ranges)) < out_length:
        ranges += 1
    dup2 = 256 + 8 * ranges
    symbols = AdaptiveHuffman(bits, dup2 + 3)
    window = bytearray(LZCOMP_PRELOAD + out_length)
    index = 0
    for high in range(32):
        for low in range(96):
            window[index] = high
            window[index + 1] = low
            index += 2
    for value in range(256):
        window[index:index + 4] = bytes((value,)) * 4
        index += 4
    position = LZCOMP_PRELOAD
    end = LZCOMP_PRELOAD + out_length
    while position < end:
        symbol = symbols.read()
        if symbol < 256:
            window[position] = symbol
            position += 1
        elif symbol - dup2 in (0, 1, 2):
            window[position] = window[position - 2 * (symbol - dup2 + 1)]
            position += 1
        else:
            code = symbol - 256
            ranges_used = code // 8 + 1
            require(ranges_used <= ranges, 'LZCOMP distance range out of bounds')
            code %= 8
            length = 0
            while True:
                done = not code & 4
                length = (length << 2) | (code & 3)
                require(length <= out_length, 'LZCOMP length out of bounds')
                if done:
                    break
                code = lengths.read()
            length += 2
            distance = 0
            for _ in range(ranges_used):
                distance = (distance << 3) | distances.read()
            distance += 1
            if distance >= LZCOMP_MAX_2BYTE_DIST:
                length += 1
            require(length <= end - position and distance + length - 1 <= position, 'LZCOMP copy out of bounds')
            start = position - distance - length + 1
            for offset in range(length):
                window[position] = window[start + offset]
                position += 1
    raw = bytes(window[LZCOMP_PRELOAD:])
    if not run_length:
        return raw
    out = bytearray()
    state = 'initial'
    escape = count = 0
    for value in raw:
        if state == 'initial':
            escape, state = value, 'normal'
        elif state == 'normal':
            if value == escape:
                state = 'escape'
            else:
                out.append(value)
        elif state == 'escape':
            if value == 0:
                out.append(escape)
                state = 'normal'
            else:
                count, state = value, 'repeat'
        else:
            out += bytes((value,)) * count
            state = 'normal'
        require(len(out) <= limit, 'run-length output exceeds its bound')
    require(state == 'normal' or (state == 'initial' and not raw), 'run-length stream ends inside an escape')
    return bytes(out)


def mtx_block1(font):
    """Return (facts, verbatim tables, transformed tags) from MTX block 1 (CTF)."""
    require(len(font) >= 10, 'MTX header truncated')
    version = font[0]
    first, second = int.from_bytes(font[4:7], 'big'), int.from_bytes(font[7:10], 'big')
    require(10 <= first <= second <= len(font), 'MTX block offsets out of bounds')
    block = lzcomp_unpack(font[10:first], version)
    require(len(block) >= 12, 'CTF header truncated')
    count = struct.unpack('>H', block[4:6])[0]
    require(0 < count <= LIMITS['tables'] and len(block) >= 12 + 16 * count, 'CTF table directory out of bounds')
    verbatim = {}
    transformed = []
    for position in range(count):
        raw_tag, _, offset, length = struct.unpack('>4sIII', block[12 + 16 * position:28 + 16 * position])
        tag = raw_tag.decode('latin-1')
        require(tag not in verbatim and tag not in transformed, 'duplicate CTF table ' + tag)
        if tag in CTF_TRANSFORMED:
            transformed.append(tag)
            continue
        require(offset + length <= len(block), 'CTF table outside block 1: ' + tag)
        verbatim[tag] = block[offset:offset + length]
    facts = {'mtxVersion': version, 'copyLimit': int.from_bytes(font[1:4], 'big'), 'block1Bytes': len(block), 'verbatimTableTags': sorted(verbatim), 'transformedTableTags': sorted(transformed)}
    return facts, verbatim


def parse_eot(data):
    """Return the EOT header facts and, when the font data is plain, its tables."""
    require(len(data) >= 82, 'EOT header truncated')
    eot_size, font_size, version, flags = struct.unpack('<IIII', data[:16])
    require(eot_size == len(data), 'EOT size field differs from the file')
    require(version in (0x00010000, 0x00020001, 0x00020002), 'unknown EOT version')
    require(struct.unpack('<H', data[34:36])[0] == EOT_MAGIC, 'EOT magic number differs')
    offset = 80
    names = []
    for _ in range(4):
        require(offset + 4 <= len(data), 'EOT name truncated')
        padding, size = struct.unpack('<HH', data[offset:offset + 4])
        require(padding == 0, 'EOT padding is not zero')
        offset += 4
        require(offset + size <= len(data), 'EOT name outside the file')
        names.append(utf16le(data[offset:offset + size]))
        offset += size
    require(font_size <= len(data) and font_size > 0, 'EOT font data size out of bounds')
    font = data[len(data) - font_size:]
    facts = {'version': '0x%08x' % version, 'flags': '0x%08x' % flags, 'familyName': names[0], 'styleName': names[1], 'versionName': names[2], 'fullName': names[3], 'fontDataBytes': font_size, 'mtxCompressed': bool(flags & EOT_FLAG_MTX), 'xorObfuscated': bool(flags & EOT_FLAG_XOR), 'subsetFlag': bool(flags & EOT_FLAG_SUBSET)}
    if facts['xorObfuscated']:
        return facts, None, None
    if facts['mtxCompressed']:
        mtx, verbatim = mtx_block1(font)
        facts['mtx'] = mtx
        return facts, None, verbatim
    return facts, parse_sfnt(font), None


def name_records(tables):
    require('name' in tables, 'font has no name table')
    data = tables['name']
    require(len(data) >= 6, 'name table truncated')
    _, count, storage = struct.unpack('>HHH', data[:6])
    require(count <= LIMITS['names'] and len(data) >= 6 + 12 * count, 'name records out of bounds')
    found = {}
    for index in range(count):
        platform, encoding, language, name_id, length, offset = struct.unpack('>HHHHHH', data[6 + 12 * index:18 + 12 * index])
        if name_id not in NAME_IDS:
            continue
        start = storage + offset
        require(start + length <= len(data), 'name string outside the table')
        raw = data[start:start + length]
        if platform in (0, 3):
            require(length % 2 == 0, 'UTF-16 name string has odd length')
            text = raw.decode('utf-16-be')
        elif platform == 1 and encoding == 0:
            text = raw.decode('latin-1')
        else:
            continue
        found.setdefault(NAME_IDS[name_id], set()).add(text)
    return {key: sorted(values) for key, values in sorted(found.items())}


def table_digests(tables):
    if tables is None:
        return None
    return {tag: [len(body), sha256(body)] for tag, body in sorted(tables.items())}


def digest_of(digests):
    if digests is None:
        return None
    rows = [[tag] + list(value) for tag, value in sorted(digests.items())]
    return sha256(json.dumps(rows, separators=(',', ':')).encode())


def tables_digest(tables):
    return digest_of(table_digests(tables))


def analyse(name, data):
    extension = name.rsplit('.', 1)[-1]
    row = {'member': MEMBER_PREFIX + name, 'format': extension, 'bytes': len(data), 'sha256': sha256(data), 'gitBlobSha1': git_blob(data)}
    tables = verbatim = None
    if extension == 'ttf':
        tables = parse_sfnt(data)
    elif extension == 'woff':
        _, tables, blocks = parse_woff(data)
        row['woffBlocks'] = blocks
    elif extension == 'eot':
        facts, tables, verbatim = parse_eot(data)
        row['eot'] = facts
    else:
        raise Refused('unsupported font format: ' + name)
    # A complete table set gets one digest; MTX block 1 gives only its verbatim
    # tables, so it records per-table digests and never a complete-set digest.
    readable = tables if tables is not None else verbatim
    row['sfntTablesSHA256'] = tables_digest(tables)
    row['tableDigests'] = table_digests(readable)
    row['embeddedNames'] = name_records(readable) if readable is not None else None
    return row


def family_of(name):
    base = name.rsplit('/', 1)[-1]
    for prefix, family in FAMILY_OF_MEMBER:
        if base.startswith(prefix):
            return family
    raise Refused('member has no known family: ' + name)


def read_json(path, limit=8 * 1024 * 1024):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, 'record is not a bounded regular file: ' + str(path))
    return json.loads(path.read_bytes())


def earlier_partition(repository):
    material = read_json(Path(repository) / EARLIER_RECORDS['material'])
    primary = read_json(Path(repository) / EARLIER_RECORDS['primary'])
    compiler = primary['compiler']
    require(material['compiler']['sha256'] == compiler['sha256'], 'earlier records name different compiler JARs')
    remaining = primary['partition']['remainingMembers']
    exact = {m['compilerMember']: m for m in material['members'] if m.get('exactPayloadMatch') is True}
    hosted = {m['compilerMember']: m for m in primary['members'] if m.get('exactPayloadMatch') is True}
    every = list(exact) + list(hosted) + list(remaining)
    require(len(every) == len(set(every)) == primary['partition']['compilerFontFiles'], 'earlier partition does not close')
    inventory = read_json(Path(repository) / INVENTORY_RECORD)
    inputs = [i for i in inventory['inputs'] if i.get('artifact') == compiler['artifact']]
    require(len(inputs) == 1 and inputs[0]['sha256'] == compiler['sha256'] and inputs[0]['bytes'] == compiler['bytes'], 'component inventory names another compiler JAR')
    resources = {}
    for row in inventory['scalaCompilerResources']:
        if row['member'] in every:
            require(row['member'] not in resources, 'component inventory lists a font member twice')
            resources[row['member']] = {'bytes': row['bytes'], 'sha256': row['sha256']}
    require(sorted(resources) == sorted(every), 'component inventory does not list every font member')
    return {'compiler': compiler, 'exact': exact, 'hosted': hosted, 'remaining': remaining, 'members': sorted(every), 'materialUpstream': material['upstream'], 'inventory': resources}


def fetch(url, limit):
    require(url.startswith('https://'), 'only https downloads')
    request = urllib.request.Request(url, headers={'User-Agent': 'checktrail-evidence/1'})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read(limit + 1)
    require(len(body) <= limit, 'download exceeds its bound: ' + url)
    return body


def acquire(arguments):
    output = Path(arguments.output)
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())), 'acquire needs a new or empty output directory')
    partition = earlier_partition(arguments.repository)
    output.mkdir(parents=True, exist_ok=True)
    jar = fetch(JAR_URL, LIMITS['jar'])
    require(len(jar) == partition['compiler']['bytes'] and sha256(jar) == partition['compiler']['sha256'], 'compiler JAR differs from its pin')
    (output / 'scala-compiler.jar').write_bytes(jar)
    members = jar_members(output / 'scala-compiler.jar', partition)
    receipts = []
    for row in PRIMARY_PAYLOADS:
        body = fetch(row['url'], LIMITS['font'])
        expected = members[row['member']]
        require(body == expected, 'hosted payload differs from its member: ' + row['url'])
        (output / ('payload-' + sha256(body))).write_bytes(body)
        receipts.append({'url': row['url'], 'bytes': len(body), 'sha256': sha256(body)})
    for row in UPSTREAM_FILES:
        url = 'https://raw.githubusercontent.com/google/fonts/' + row['commit'] + '/' + row['path']
        body = fetch(url, LIMITS['notice'] if row['kind'] == 'notice' else LIMITS['font'])
        require(git_blob(body) == row['gitBlobSha1'], 'upstream file differs from its git blob: ' + row['path'])
        (output / ('upstream-' + row['gitBlobSha1'])).write_bytes(body)
        receipts.append({'url': url, 'bytes': len(body), 'sha256': sha256(body)})
    (output / 'ACQUIRED.json').write_bytes(acquisition_receipt(receipts))
    return {'acquired': len(receipts) + 1}


def acquisition_receipt(entries):
    """The exact bytes acquire writes; the record binds them by SHA-256."""
    return (json.dumps(entries, indent=2, sort_keys=True) + '\n').encode()


def hosted_acquisition(source, payloads, by_name):
    """Each newly claimed hosted payload must have been fetched, retained and compared."""
    receipt = Path(source) / 'ACQUIRED.json'
    require(receipt.is_file() and not receipt.is_symlink(), 'acquisition receipt missing; run acquire first')
    raw = receipt.read_bytes()
    entries = json.loads(raw)
    require(acquisition_receipt(entries) == raw, 'acquisition receipt is not in its canonical form')
    by_url = {}
    for entry in entries:
        require(entry['url'] not in by_url, 'acquisition receipt lists a URL twice')
        by_url[entry['url']] = entry
    for payload in payloads:
        entry = by_url.get(payload['url'])
        require(entry is not None, 'hosted payload was not acquired: ' + payload['url'])
        path = Path(source) / ('payload-' + entry['sha256'])
        require(path.is_file() and not path.is_symlink(), 'retained hosted payload missing: ' + payload['url'])
        body = path.read_bytes()
        row = by_name[MEMBER_PREFIX + payload['member']]
        require(len(body) == entry['bytes'] and sha256(body) == entry['sha256'] == row['sha256'], 'retained hosted payload differs from its member: ' + payload['url'])
    return {'receipt': 'ACQUIRED.json', 'bytes': len(raw), 'sha256': sha256(raw), 'entries': entries}


def jar_members(path, partition):
    data = Path(path).read_bytes()
    require(len(data) == partition['compiler']['bytes'] and sha256(data) == partition['compiler']['sha256'], 'compiler JAR differs from its pin')
    archive = zipfile.ZipFile(io.BytesIO(data))
    fonts = sorted(n for n in archive.namelist() if n.startswith(MEMBER_PREFIX) and n.rsplit('.', 1)[-1] in FONT_EXTENSIONS)
    require(fonts == partition['members'], 'JAR font members differ from the earlier partition')
    out = {}
    for name in fonts:
        info = archive.getinfo(name)
        require(info.file_size <= LIMITS['font'], 'font member exceeds its bound')
        out[name[len(MEMBER_PREFIX):]] = archive.read(name)
    return out


def classify(rows, partition, upstream_bodies, notices, acquisition):
    by_name = {row['member']: row for row in rows}
    for name, earlier in list(partition['exact'].items()):
        row = by_name[name]
        require(row['sha256'] == earlier['sha256'], 'earlier exact binding differs from the JAR')
        row.update(state='bound-exact-source', binding={'source': 'earlier-record', 'record': EARLIER_RECORDS['material'], 'repository': partition['materialUpstream']['repository'], 'commit': partition['materialUpstream']['commit'], 'path': earlier['sourcePath'], 'gitBlobSha1': earlier['gitBlobSha1'], 'sha256': earlier['sha256']})
    for name, earlier in partition['hosted'].items():
        row = by_name[name]
        require(row['sha256'] == earlier['sha256'], 'earlier hosted binding differs from the JAR')
        row.update(state='bound-primary-payload', binding={'source': 'earlier-record', 'record': EARLIER_RECORDS['primary'], 'url': earlier['primaryPayloadUrl'], 'bytes': earlier['bytes'], 'sha256': earlier['sha256']})
    for payload in PRIMARY_PAYLOADS:
        row = by_name[MEMBER_PREFIX + payload['member']]
        if payload['earlier']:
            require(row.get('state') == 'bound-primary-payload', 'earlier payload not carried over')
            continue
        entry = [e for e in acquisition['entries'] if e['url'] == payload['url']]
        row.update(state='bound-primary-payload', binding={'source': 'this-record', 'url': payload['url'], 'bytes': entry[0]['bytes'], 'sha256': entry[0]['sha256']})
    for entry in UPSTREAM_FILES:
        if entry['kind'] != 'font':
            continue
        body = upstream_bodies[entry['gitBlobSha1']]
        row = by_name[MEMBER_PREFIX + entry['member']]
        require('state' not in row and sha256(body) == row['sha256'], 'upstream font is not the member')
        row.update(state='bound-exact-source', binding={'source': 'this-record', 'repository': GOOGLE_FONTS, 'commit': entry['commit'], 'path': entry['path'], 'gitBlobSha1': entry['gitBlobSha1'], 'sha256': sha256(body)})
    bound = {row['sfntTablesSHA256']: row for row in rows if row.get('state') in BINDING_STATES and row['sfntTablesSHA256']}
    for row in rows:
        if 'state' in row:
            continue
        target = bound.get(row['sfntTablesSHA256']) if row['sfntTablesSHA256'] else None
        if target is not None and target['format'] != row['format']:
            row.update(state='bound-derived-container', binding={'source': 'table-equality', 'boundMember': target['member'], 'sfntTablesSHA256': row['sfntTablesSHA256']})
            continue
        mtx = (row.get('eot') or {}).get('mtx')
        matches = [t for t in rows if mtx and t.get('state') in BINDING_STATES and mtx_tables_match(row, t)]
        if matches:
            target = sorted(matches, key=lambda t: t['member'])[0]
            row.update(state='bound-derived-container', binding={'source': 'mtx-block1-table-equality', 'boundMember': target['member'], 'comparedTables': mtx['verbatimTableTags'], 'notComparedTables': mtx['transformedTableTags'], 'transformedTablesClaimed': False})
            continue
        family = family_of(row['member'])
        names = row['embeddedNames'] or {}
        strings = sorted(set(names.get('licenseDescription', []) + names.get('licenseURL', [])))
        notice = notices.get(family)
        if strings and notice is not None:
            row.update(state='attributed-embedded-notice', attribution={'family': family, 'embeddedLicenseStrings': strings, 'retainedNotice': notice['file']})
            continue
        eot = row.get('eot') or {}
        if eot.get('mtxCompressed'):
            reason = 'MTX block 1 decoded, but its verbatim tables match no bound member and its name table carries no license string'
        elif not strings:
            reason = 'no license string in the member name table and no exact payload or source located'
        else:
            reason = 'no retained notice for the family'
        row.update(state='unbound', reason=reason)
    for row in rows:
        family = family_of(row['member'])
        notice = notices.get(family)
        names = row['embeddedNames'] or {}
        urls = sorted(names.get('licenseURL', []))
        coverage = {'family': family, 'retainedNotice': notice['file'] if notice else None, 'embeddedLicenseURLs': urls if row['embeddedNames'] is not None else None}
        if notice is not None and row['embeddedNames'] is not None:
            coverage['embeddedReferenceMatchesNotice'] = bool(urls) and all(u in FAMILY_LICENSE_URLS[notice['license']] for u in urls)
        else:
            coverage['embeddedReferenceMatchesNotice'] = None
        row['noticeCoverage'] = coverage


def mtx_tables_match(row, target):
    """Every verbatim block-1 table equals the target's; the tag sets are identical."""
    mtx = row['eot']['mtx']
    digests = target.get('tableDigests')
    if not digests or target['format'] == row['format'] or not mtx['verbatimTableTags']:
        return False
    if set(digests) != set(mtx['verbatimTableTags']) | set(mtx['transformedTableTags']):
        return False
    return all(row['tableDigests'][tag] == digests[tag] for tag in mtx['verbatimTableTags'])


def build(arguments):
    partition = earlier_partition(arguments.repository)
    source = Path(arguments.input)
    members = jar_members(source / 'scala-compiler.jar', partition)
    rows = [analyse(name, members[name]) for name in sorted(members)]
    upstream = {}
    for entry in UPSTREAM_FILES:
        body = (source / ('upstream-' + entry['gitBlobSha1'])).read_bytes()
        require(git_blob(body) == entry['gitBlobSha1'], 'acquired upstream file differs from its pin')
        upstream[entry['gitBlobSha1']] = body
    notices_dir = Path(arguments.notices)
    notices_dir.mkdir(parents=True, exist_ok=True)
    retained = []
    by_family = {}
    for entry in UPSTREAM_FILES:
        if entry['kind'] != 'notice':
            continue
        body = upstream[entry['gitBlobSha1']]
        name = sha256(body) + '.txt'
        (notices_dir / name).write_bytes(body)
        row = {'file': name, 'bytes': len(body), 'sha256': sha256(body), 'gitBlobSha1': entry['gitBlobSha1'], 'repository': GOOGLE_FONTS, 'commit': entry['commit'], 'path': entry['path'], 'family': entry['family'], 'license': entry['license']}
        retained.append(row)
        by_family[entry['family']] = row
    by_name = {row['member']: row for row in rows}
    acquisition = hosted_acquisition(source, [p for p in PRIMARY_PAYLOADS if not p['earlier']], by_name)
    classify(rows, partition, upstream, by_family, acquisition)
    record = assemble(rows, partition, retained, arguments)
    record['acquisition'] = acquisition
    check(record, arguments.repository, notices_dir, PRIMARY_PAYLOADS, UPSTREAM_FILES)
    Path(arguments.output).write_text(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + '\n')
    return summary(record)


def assemble(rows, partition, retained, arguments):
    counts = {state: sum(1 for r in rows if r['state'] == state) for state in STATES}
    remaining = set(partition['remaining'])
    remaining_counts = {state: sum(1 for r in rows if r['state'] == state and r['member'] in remaining) for state in STATES}
    unbound = [r['member'] for r in rows if r['state'] == 'unbound']
    partial = [r['member'] for r in rows if (r.get('binding') or {}).get('source') == 'mtx-block1-table-equality']
    differs = [r['member'] for r in rows if r['noticeCoverage']['embeddedReferenceMatchesNotice'] is False]
    unavailable = [r['member'] for r in rows if r['noticeCoverage']['retainedNotice'] is not None and r['embeddedNames'] is None]
    no_notice = [r['member'] for r in rows if r['noticeCoverage']['retainedNotice'] is None and r['noticeCoverage']['family'] != 'Material Icons']
    return {
        'schemaVersion': SCHEMA_VERSION,
        'profile': PROFILE,
        'observedAt': arguments.observed_at,
        'scope': 'Data-only binding and attribution of every font member of the selected Scala 2.13.18 compiler JAR. Containers are parsed as bytes; no font renderer, converter, generator or upstream script ran. MTX-compressed EOT data is decoded only to block 1, so an MTX binding covers its verbatim tables and never the CTF-transformed glyf, loca, cvt, hdmx or VDMX.',
        'compiler': {'artifact': 'scala-compiler-2.13.18.jar', 'url': JAR_URL, 'bytes': partition['compiler']['bytes'], 'sha256': partition['compiler']['sha256']},
        'extends': EARLIER_RECORDS,
        'members': rows,
        'partition': {'compilerFontFiles': len(rows), 'counts': counts, 'earlierRemainingMembers': sorted(remaining), 'earlierRemainingCounts': remaining_counts, 'unboundMembers': unbound, 'mtxBlock1PartialBindings': partial},
        'retainedNotices': retained,
        'noticeGaps': {'embeddedReferenceDiffersFromRetainedNotice': differs, 'embeddedReferenceUnavailable': unavailable, 'familiesWithoutRetainedNotice': sorted(set(family_of(m) for m in no_notice)), 'materialIconsNotice': 'CC-BY-4.0 root notice retained by ' + EARLIER_RECORDS['material']},
        'search': {
            'method': 'Versioned fonts.gstatic.com URLs collected from public code search results, then identifiers composed from the observed 21-character prefixes and 22-character tails of the same family; only an exact SHA-256 match with a member counts.',
            'candidateURLsCollected': arguments.collected,
            'composedEOTCandidates': arguments.composed,
            'responses200': arguments.responses,
            'exactNewMatches': sum(1 for p in PRIMARY_PAYLOADS if not p['earlier']),
            'privateReceiptSHA256': arguments.receipt_sha256,
        },
        'mtxDecoder': {'algorithm': 'LZCOMP with adaptive Huffman and the run-length layer, block 1 only', 'specification': 'https://www.w3.org/Submission/MTX/', 'portedFrom': 'https://github.com/umanwizard/libeot/tree/4462776e6c4b8c984c16725c3b87bb81dc72ee61/src/lzcomp', 'ctfDirectoryChecksumsAreZero': True, 'integrity': 'exact declared output length, bounded copies and CTF directory bounds; an MTX binding also requires every verbatim table to equal the bound member byte for byte'},
        'fontGenerationReproduced': False,
        'conversionOrSubsettingReproduced': False,
        'completeFontAttributionVerified': not unbound,
        'completeNoticeClosureVerified': not unbound and not differs and not no_notice and not unavailable,
        'gateAComplete': False,
        'inferenceInvoked': False,
        'fieldEvaluationExecuted': False,
    }


def summary(record):
    return {'members': len(record['members']), 'counts': record['partition']['counts'], 'earlierRemainingCounts': record['partition']['earlierRemainingCounts'], 'unbound': len(record['partition']['unboundMembers']), 'completeFontAttributionVerified': record['completeFontAttributionVerified']}


def check(record, repository, notices_dir, payloads=None, upstream=None):
    """Data-only consistency check of a record; raises Refused on the first failure.

    Bindings are compared with the earlier records and with the declared
    PRIMARY_PAYLOADS and UPSTREAM_FILES tuples, never only with themselves.
    """
    payloads = PRIMARY_PAYLOADS if payloads is None else payloads
    upstream = UPSTREAM_FILES if upstream is None else upstream
    require(record.get('schemaVersion') == SCHEMA_VERSION and record.get('profile') == PROFILE, 'record schema or profile differs')
    partition = earlier_partition(repository)
    declared_hosted = {MEMBER_PREFIX + p['member']: p for p in payloads if not p['earlier']}
    declared_sources = {MEMBER_PREFIX + e['member']: e for e in upstream if e['kind'] == 'font'}
    acquisition = record.get('acquisition') or {}
    entries = acquisition.get('entries')
    require(type(entries) is list and sha256(acquisition_receipt(entries)) == acquisition.get('sha256') and len(acquisition_receipt(entries)) == acquisition.get('bytes'), 'acquisition entries differ from the bound receipt')
    acquired = {e['url']: e for e in entries}
    compiler = record['compiler']
    require(compiler['bytes'] == partition['compiler']['bytes'] and compiler['sha256'] == partition['compiler']['sha256'], 'record names another compiler JAR')
    rows = record['members']
    names = [row['member'] for row in rows]
    require(len(names) == len(set(names)), 'a member is classified more than once')
    require(sorted(names) == partition['members'], 'record members differ from the earlier partition')
    by_name = {row['member']: row for row in rows}
    for row in rows:
        require(row.get('state') in STATES, 'unknown state for ' + row['member'])
        require(partition['inventory'][row['member']] == {'bytes': row['bytes'], 'sha256': row['sha256']}, 'member identity differs from the component inventory: ' + row['member'])
        require(row['format'] == row['member'].rsplit('.', 1)[-1] and row['format'] in FONT_EXTENSIONS, 'format differs from the member name')
        require(re.fullmatch('[0-9a-f]{64}', row['sha256']) and re.fullmatch('[0-9a-f]{40}', row['gitBlobSha1']), 'member identity malformed')
        eot = row.get('eot')
        if row['format'] == 'eot':
            require(type(eot) is dict, 'EOT facts missing')
            if eot['xorObfuscated']:
                require(row['sfntTablesSHA256'] is None and row.get('tableDigests') is None and row['embeddedNames'] is None, 'tables claimed for undecoded EOT data')
            elif eot['mtxCompressed']:
                mtx = eot.get('mtx')
                require(type(mtx) is dict and row['sfntTablesSHA256'] is None, 'complete table set claimed for MTX block 1')
                require(sorted(row.get('tableDigests') or {}) == mtx['verbatimTableTags'], 'MTX verbatim tables differ from their digests')
                require(set(mtx['transformedTableTags']) <= set(CTF_TRANSFORMED) and not set(mtx['verbatimTableTags']) & set(CTF_TRANSFORMED), 'CTF-transformed table counted as verbatim')
        if not ((eot or {}).get('mtxCompressed')) and row.get('tableDigests') is not None:
            require(digest_of(row['tableDigests']) == row['sfntTablesSHA256'], 'table digests differ from the table-set digest')
        state = row['state']
        binding = row.get('binding') or {}
        if state == 'bound-exact-source':
            require(binding.get('sha256') == row['sha256'] and binding.get('gitBlobSha1') == row['gitBlobSha1'], 'exact source differs from the member')
            require(re.fullmatch('[0-9a-f]{40}', binding.get('commit', '')) and binding.get('path'), 'exact source is not pinned to a commit and path')
        elif state == 'bound-primary-payload':
            require(binding.get('url', '').startswith(GSTATIC) and binding.get('sha256') == row['sha256'] and binding.get('bytes') == row['bytes'], 'hosted payload differs from the member')
        elif state == 'bound-derived-container':
            target = by_name.get(binding.get('boundMember'))
            require(target is not None and target['state'] in BINDING_STATES, 'derived container must point at a directly bound member')
            if binding.get('source') == 'mtx-block1-table-equality':
                mtx = (row.get('eot') or {}).get('mtx') or {}
                require(mtx and binding.get('comparedTables') == mtx['verbatimTableTags'] and binding.get('notComparedTables') == mtx['transformedTableTags'] and binding.get('transformedTablesClaimed') is False, 'MTX binding does not state exactly which tables it compares')
                digests = target.get('tableDigests') or {}
                require(mtx['verbatimTableTags'] and set(digests) == set(mtx['verbatimTableTags']) | set(mtx['transformedTableTags']), 'MTX block 1 table set differs from the bound member')
                require(all(row['tableDigests'][tag] == digests[tag] for tag in mtx['verbatimTableTags']), 'MTX verbatim table differs from the bound member')
            else:
                require(binding.get('source') == 'table-equality' and row['sfntTablesSHA256'] is not None and binding.get('sfntTablesSHA256') == row['sfntTablesSHA256'] == target['sfntTablesSHA256'], 'derived container tables differ from the bound member')
            require(target['format'] != row['format'], 'derived container has the bound member format')
        elif state == 'attributed-embedded-notice':
            attribution = row.get('attribution') or {}
            strings = (row.get('embeddedNames') or {}).get('licenseDescription', []) + (row.get('embeddedNames') or {}).get('licenseURL', [])
            require(attribution.get('embeddedLicenseStrings') and set(attribution['embeddedLicenseStrings']) <= set(strings), 'attribution has no license string from the member itself')
            family_files = [n['file'] for n in record['retainedNotices'] if n['family'] == family_of(row['member'])]
            require(attribution.get('retainedNotice') in {n['file'] for n in record['retainedNotices']}, 'attribution names no retained notice')
            require(family_files == [attribution['retainedNotice']], 'attribution names another family notice')
            require(attribution.get('family') == family_of(row['member']), 'attribution family differs')
        else:
            require(isinstance(row.get('reason'), str) and row['reason'], 'unbound member has no reason')
            require('binding' not in row and 'attribution' not in row, 'unbound member carries a binding')
        if state == 'attributed-embedded-notice':
            require(row.get('tableDigests') and 'name' in row['tableDigests'], 'undecoded member cannot be attributed')
        if row['member'] in partition['exact']:
            earlier = partition['exact'][row['member']]
            require(state == 'bound-exact-source' and binding.get('source') == 'earlier-record' and binding.get('sha256') == earlier['sha256'] == row['sha256'], 'earlier exact binding not carried over')
            require((binding.get('repository'), binding.get('commit'), binding.get('path'), binding.get('gitBlobSha1')) == (partition['materialUpstream']['repository'], partition['materialUpstream']['commit'], earlier['sourcePath'], earlier['gitBlobSha1']), 'earlier exact source tuple differs')
        if row['member'] in partition['hosted']:
            earlier = partition['hosted'][row['member']]
            require(state == 'bound-primary-payload' and binding.get('source') == 'earlier-record' and binding.get('url') == earlier['primaryPayloadUrl'] and binding.get('sha256') == earlier['sha256'] == row['sha256'], 'earlier hosted binding not carried over')
        if row['member'] in declared_sources:
            entry = declared_sources[row['member']]
            require(state == 'bound-exact-source' and binding.get('source') == 'this-record', 'declared upstream source binding missing')
            require((binding.get('repository'), binding.get('commit'), binding.get('path'), binding.get('gitBlobSha1')) == (GOOGLE_FONTS, entry['commit'], entry['path'], entry['gitBlobSha1']), 'exact source differs from its declared upstream file')
        if row['member'] in declared_hosted:
            require(state == 'bound-primary-payload' and binding.get('source') == 'this-record' and binding.get('url') == declared_hosted[row['member']]['url'], 'declared hosted payload binding missing or moved')
            entry = acquired.get(binding['url'])
            require(entry is not None and entry['sha256'] == binding.get('sha256') == row['sha256'] and entry['bytes'] == binding.get('bytes') == row['bytes'], 'hosted payload was not acquired as the member')
        if binding.get('source') == 'this-record':
            require(row['member'] in declared_sources or row['member'] in declared_hosted, 'binding names no declared source or payload')
        elif state in BINDING_STATES:
            require(row['member'] in partition['exact'] or row['member'] in partition['hosted'], 'binding names no earlier record entry')
    files = set()
    for notice in record['retainedNotices']:
        path = Path(notices_dir) / notice['file']
        require(notice['file'] == notice['sha256'] + '.txt' and path.is_file() and not path.is_symlink(), 'retained notice missing: ' + notice['file'])
        body = path.read_bytes()
        require(len(body) == notice['bytes'] and sha256(body) == notice['sha256'] and git_blob(body) == notice['gitBlobSha1'], 'retained notice bytes differ: ' + notice['file'])
        require(re.fullmatch('[0-9a-f]{40}', notice['commit']), 'retained notice not pinned to a commit')
        files.add(notice['file'])
    require(len(files) == len(record['retainedNotices']), 'retained notice listed twice')
    declared_notices = sorted((GOOGLE_FONTS, e['commit'], e['path'], e['family'], e['license'], e['gitBlobSha1']) for e in upstream if e['kind'] == 'notice')
    retained_notices = sorted((n.get('repository'), n.get('commit'), n.get('path'), n.get('family'), n.get('license'), n.get('gitBlobSha1')) for n in record['retainedNotices'])
    require(retained_notices == declared_notices, 'retained notices differ from the declared upstream notices')
    family_notices = {}
    for notice in record['retainedNotices']:
        require(notice['family'] not in family_notices and notice['license'] in FAMILY_LICENSE_URLS, 'retained notice family or license invalid')
        family_notices[notice['family']] = notice
    differs = []
    unavailable = []
    without = set()
    for row in rows:
        coverage = row['noticeCoverage']
        family = family_of(row['member'])
        notice = family_notices.get(family)
        names = row.get('embeddedNames')
        urls = sorted(names.get('licenseURL', [])) if names is not None else None
        require(coverage.get('family') == family and coverage.get('retainedNotice') == (notice['file'] if notice else None) and coverage.get('embeddedLicenseURLs') == urls, 'notice coverage differs from the member and its family notice')
        matches = (bool(urls) and all(u in FAMILY_LICENSE_URLS[notice['license']] for u in urls)) if notice is not None and names is not None else None
        require(coverage.get('embeddedReferenceMatchesNotice') is matches, 'notice reference comparison differs from the recorded URLs')
        if matches is False:
            differs.append(row['member'])
        if notice is not None and names is None:
            unavailable.append(row['member'])
        if notice is None and family != 'Material Icons':
            without.add(family)
    counts = {state: sum(1 for r in rows if r['state'] == state) for state in STATES}
    stated = record['partition']
    require(stated['counts'] == counts and stated['compilerFontFiles'] == len(rows), 'partition counts differ from the members')
    require(sorted(stated['earlierRemainingMembers']) == sorted(partition['remaining']), 'earlier remaining members differ')
    remaining = set(partition['remaining'])
    require(stated['earlierRemainingCounts'] == {s: sum(1 for r in rows if r['state'] == s and r['member'] in remaining) for s in STATES}, 'earlier remaining counts differ')
    unbound = sorted(r['member'] for r in rows if r['state'] == 'unbound')
    require(sorted(stated['unboundMembers']) == unbound, 'unbound list differs')
    partial = sorted(r['member'] for r in rows if (r.get('binding') or {}).get('source') == 'mtx-block1-table-equality')
    require(sorted(stated['mtxBlock1PartialBindings']) == partial, 'partial MTX binding list differs')
    require(record['completeFontAttributionVerified'] is (not unbound), 'font attribution closure overclaimed or understated')
    gaps = record['noticeGaps']
    require(sorted(gaps['embeddedReferenceDiffersFromRetainedNotice']) == sorted(differs) and sorted(gaps['familiesWithoutRetainedNotice']) == sorted(without), 'notice gaps differ from the recomputed comparison')
    require(sorted(gaps.get('embeddedReferenceUnavailable', [None])) == sorted(unavailable), 'unavailable notice comparisons differ from the recomputed list')
    notice_closed = not unbound and not differs and not without and not unavailable
    require(record['completeNoticeClosureVerified'] is notice_closed, 'notice closure overclaimed or understated')
    for flag in ('fontGenerationReproduced', 'conversionOrSubsettingReproduced', 'gateAComplete', 'inferenceInvoked', 'fieldEvaluationExecuted'):
        require(record[flag] is False, flag + ' must stay false')
    return summary(record)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    command = sub.add_parser('check-record')
    command.add_argument('record')
    command.add_argument('--repository', required=True)
    command.add_argument('--notices')
    command = sub.add_parser('acquire')
    command.add_argument('--output', required=True)
    command.add_argument('--repository', required=True)
    command.add_argument('--operator-trust-execution', action='store_true')
    command = sub.add_parser('build')
    for name in ('--input', '--repository', '--output', '--notices', '--observed-at', '--receipt-sha256'):
        command.add_argument(name, required=True)
    for name in ('--collected', '--composed', '--responses'):
        command.add_argument(name, required=True, type=int)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == 'acquire':
            if not arguments.operator_trust_execution:
                print('acquire needs --operator-trust-execution; project data and tool arguments cannot grant it', file=sys.stderr)
                return 2
            result = acquire(arguments)
        elif arguments.command == 'build':
            result = build(arguments)
        else:
            record_path = Path(arguments.record)
            notices = arguments.notices or str(record_path.with_name(record_path.stem + '-notices'))
            result = check(read_json(record_path), arguments.repository, notices)
    except (Refused, KeyError, TypeError, ValueError, struct.error, zipfile.BadZipFile, zlib.error, OSError) as error:
        print('refused: ' + (str(error) or type(error).__name__), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
