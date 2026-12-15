from __future__ import annotations

import random
import uuid
import logging
import os
import posixpath
import re
import zipfile
from typing import Any

import xml.etree.ElementTree as ET  # type: ignore

from .archive import ZipParser

# pylint: disable=line-too-long


def _parse_xml(full_path: str) -> tuple[ET.ElementTree, dict[str, str]]:
    """ This function parses XML, with namespace support. """
    namespace_map = dict()
    for _, (key, value) in ET.iterparse(full_path, ("start-ns", )):
        # The ns[0-9]+ namespaces are reserved for internal usage, so
        # we have to use an other nomenclature.
        if re.match('^ns[0-9]+$', key, re.IGNORECASE):  # pragma: no cover
            key = 'mat' + key[2:]

        namespace_map[key] = value
        ET.register_namespace(key, value)

    return ET.parse(full_path), namespace_map


# The OpenDocument spec fixes these namespace URIs, so matching an element by
# its `{uri}local` tag stays independent of the document's namespace prefixes
# while, unlike matching on the local name alone, not colliding with same-named
# elements from other namespaces (e.g. MathML's `annotation` in an embedded
# formula object).
_ODF_OFFICE_NS = 'urn:oasis:names:tc:opendocument:xmlns:office:1.0'
_ODF_TEXT_NS = 'urn:oasis:names:tc:opendocument:xmlns:text:1.0'
_ODF_TABLE_NS = 'urn:oasis:names:tc:opendocument:xmlns:table:1.0'
_ODF_MANIFEST_NS = 'urn:oasis:names:tc:opendocument:xmlns:manifest:1.0'

# The OOXML spec fixes these namespace URIs too, so we match elements by their
# `{uri}local` tag rather than the document's `w`/`p`/`p14` prefixes, which are
# only conventions.
_OOXML_WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_OOXML_PRESENTATION_NS = 'http://schemas.openxmlformats.org/presentationml/2006/main'
_OOXML_POWERPOINT_2010_NS = 'http://schemas.microsoft.com/office/powerpoint/2010/main'


def _remove_element_keeping_tail(parent: ET.Element, element: ET.Element) -> None:
    """ Remove `element` from `parent`, grafting its tail text onto the previous
    sibling (or the parent's own text when it's the first child), so that the
    document text surrounding an inline marker survives its removal. """
    index = list(parent).index(element)
    if element.tail:
        if index == 0:
            parent.text = (parent.text or '') + element.tail
        else:
            previous = parent[index - 1]
            previous.tail = (previous.tail or '') + element.tail
    parent.remove(element)


def _build_parent_map(tree) -> dict[ET.Element, ET.Element]:
    """ Map every element to its parent. ElementTree elements don't know their
    parent, so we build the lookup by walking each element's children. """
    parent_map = {}
    for parent in tree.iter():
        for child in parent:
            parent_map[child] = parent
    return parent_map


def _read_namespace_declarations(full_path: str) -> dict[str, str]:
    """ Return the prefixes and URIs declared by a document, keeping the first
    declaration seen for each prefix. Called before a part is rewritten, since
    each ElementTree write drops declarations only referenced from attribute
    values such as mc:Choice's `Requires`.
    """
    namespace_map: dict[str, str] = {}
    try:
        for _, (key, value) in ET.iterparse(full_path, ("start-ns", )):
            if re.match('^ns[0-9]+$', key, re.IGNORECASE):  # pragma: no cover
                key = 'mat' + key[2:]
            namespace_map.setdefault(key, value)
    except ET.ParseError:
        pass
    return namespace_map


def _restore_required_namespaces(full_path: str, namespace_map: dict[str, str]) -> None:
    """ Re-declare on the root the prefixes referenced by QName-valued
    attributes such as mc:Choice's `Requires`.

    ElementTree only emits namespace declarations for prefixes used in element
    and attribute names, so a prefix that only appears in `Requires="x15"` is
    dropped while the attribute is kept, and Office rejects the result.
    """
    with open(full_path, 'rb') as f:
        content = f.read()

    prefixes = set()
    for match in re.finditer(rb'\bRequires="([^"]*)"', content):
        prefixes.update(match.group(1).decode('utf-8', 'replace').split())

    root = re.search(
        rb"<(?![?!])([A-Za-z_][\w.:-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*?)(/?)>",
        content,
    )
    if root is None:
        return
    root_tag = root.group(0)
    additions = []
    for prefix in sorted(prefixes):
        uri = namespace_map.get(prefix)
        if not uri or not re.match(r'^[A-Za-z_][\w.-]*$', prefix):
            continue
        if ('xmlns:%s=' % prefix).encode() in root_tag:
            continue
        quoted = uri.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')
        additions.append((' xmlns:%s="%s"' % (prefix, quoted)).encode())
    if not additions:
        return

    closing = len(root.group(3)) + 1
    insert_at = root.end() - closing
    with open(full_path, 'wb') as f:
        f.write(content[:insert_at] + b''.join(additions) + content[insert_at:])


def _sort_xml_attributes(full_path: str, namespace_map: dict[str, str] | None = None) -> bool:
    """ Sort xml attributes lexicographically,
    because it's possible to fingerprint producers (MS Office, Libreoffice, …)
    since they are all using different orders.
    """
    # Go through `_parse_xml` so that the document's namespace prefixes are
    # registered, otherwise ElementTree writes them back as `ns0:`, `ns1:`, …
    tree, parsed_namespace_map = _parse_xml(full_path)
    if namespace_map is None:
        namespace_map = parsed_namespace_map
    else:
        # Prefer declarations from the document before its first rewrite,
        # since earlier ElementTree writes already dropped unused prefixes.
        namespace_map = {**parsed_namespace_map, **namespace_map}

    for element in tree.iter():
        if len(element.attrib) < 2:
            continue
        attributes = sorted(element.attrib.items())
        element.attrib.clear()
        element.attrib.update(attributes)

    tree.write(full_path, xml_declaration=True, encoding='utf-8')
    _restore_required_namespaces(full_path, namespace_map)
    return True


class MSOfficeParser(ZipParser):
    """
    The methods modifying XML documents are usually doing so in two loops:
        1. finding the tag/attributes to remove;
        2. actually editing the document
    since it's tricky to modify the XML while iterating on it.
    """
    mimetypes = {
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation'
    }
    content_types_to_keep = {
        'application/vnd.openxmlformats-officedocument.wordprocessingml.endnotes+xml',  # /word/endnotes.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml',  # /word/footnotes.xml
        'application/vnd.openxmlformats-officedocument.extended-properties+xml',  # /docProps/app.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml',  # /word/document.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.fontTable+xml',  # /word/fontTable.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml',  # /word/footer.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml',  # /word/header.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml',  # /word/styles.xml
        'application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml',  # /word/numbering.xml (used for bullet point formatting)
        'application/vnd.openxmlformats-officedocument.theme+xml',  # /word/theme/theme[0-9].xml (used for font and background coloring, etc.)
        'application/vnd.openxmlformats-package.core-properties+xml',  # /docProps/core.xml

        # for more complicated powerpoints
        'application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml',
        'application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml',
        'application/vnd.openxmlformats-officedocument.presentationml.handoutMaster+xml',
        'application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml',
        'application/vnd.openxmlformats-officedocument.drawingml.diagramLayout+xml',
        'application/vnd.openxmlformats-officedocument.drawingml.diagramStyle+xml',
        'application/vnd.openxmlformats-officedocument.drawingml.diagramColors+xml',
        'application/vnd.ms-office.drawingml.diagramDrawing+xml',

        # Do we want to keep the following ones?
        'application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml',
    }

    def __init__(self, filename):
        super().__init__(filename)

        # MSOffice documents are using various counters for cross-references,
        # we collect them all, to make sure that they're effectively counters,
        # and not unique id used for fingerprinting.
        self.__counters = {
            'cNvPr': set(),
            'rid': set(),
            }
        self.__members_to_remove: set[str] | None = None
        self.__rels_members: dict[str, bytes] | None = None

        self.files_to_keep = set(map(re.compile, {  # type: ignore
            r'^\[Content_Types\]\.xml$',
            r'^_rels/\.rels$',
            r'^xl/sharedStrings\.xml$',  # https://docs.microsoft.com/en-us/office/open-xml/working-with-the-shared-string-table
            r'^xl/calcChain\.xml$',
            r'^(?:word|ppt|xl)/_rels/(document|workbook|presentation)\.xml\.rels$',
            r'^(?:word|ppt|xl)/_rels/footer[0-9]*\.xml\.rels$',
            r'^(?:word|ppt|xl)/_rels/header[0-9]*\.xml\.rels$',
            r'^(?:word|ppt|xl)/charts/_rels/chart[0-9]+\.xml\.rels$',
            r'^(?:word|ppt|xl)/charts/colors[0-9]+\.xml$',
            r'^(?:word|ppt|xl)/charts/style[0-9]+\.xml$',
            r'^(?:word|ppt|xl)/drawings/_rels/drawing[0-9]+\.xml\.rels$',
            r'^(?:word|ppt|xl)/styles\.xml$',
            # TODO: randomize axId ( https://docs.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/089f849f-fcd6-4fa0-a281-35aa6a432a16 )
            r'^(?:word|ppt|xl)/charts/chart[0-9]*\.xml$',
            r'^xl/workbook\.xml$',
            r'^xl/worksheets/sheet[0-9]+\.xml$',
            r'^ppt/slideLayouts/_rels/slideLayout[0-9]+\.xml\.rels$',
            r'^ppt/slideLayouts/slideLayout[0-9]+\.xml$',
            r'^(?:word|ppt|xl)/tableStyles\.xml$',
            r'^(?:word|ppt|xl)/tables/table[0-9]+\.xml$',
            r'^ppt/slides/_rels/slide[0-9]*\.xml\.rels$',
            r'^ppt/slides/slide[0-9]*\.xml$',
            # https://msdn.microsoft.com/en-us/library/dd908153(v=office.12).aspx
            r'^(?:word|ppt|xl)/stylesWithEffects\.xml$',
            r'^ppt/presentation\.xml$',
            # TODO: check if p:bgRef can be randomized
            r'^ppt/slideMasters/slideMaster[0-9]+\.xml',
            r'^ppt/slideMasters/_rels/slideMaster[0-9]+\.xml\.rels',
            r'^xl/worksheets/_rels/sheet[0-9]+\.xml\.rels',
            r'^(?:word|ppt|xl)/drawings/vmlDrawing[0-9]+\.vml',
            r'^(?:word|ppt|xl)/drawings/drawing[0-9]+\.xml',
            r'^(?:word|ppt|xl)/embeddings/Microsoft_Excel_Worksheet[0-9]+\.xlsx',
            # rels for complicated powerpoints
            r'^ppt/notesSlides/_rels/notesSlide[0-9]+\.xml\.rels',
            r'^ppt/notesMasters/_rels/notesMaster[0-9]+\.xml\.rels',
            r'^ppt/handoutMasters/_rels/handoutMaster[0-9]+\.xml\.rels',
        }))
        self.files_to_omit = set(map(re.compile, {  # type: ignore
            r'^\[trash\]/',
            r'^customXml/',
            r'webSettings\.xml$',
            r'^docProps/custom\.xml$',
            r'^docProps/thumbnail.[ew]mf$',
            r'^(?:word|ppt|xl)/printerSettings/',
            r'^(?:word|ppt|xl)/theme',
            r'^(?:word|ppt|xl)/people\.xml$',
            r'^(?:word|ppt|xl)/persons/person\.xml$',
            r'^(?:word|ppt|xl)/numbering\.xml$',
            r'^(?:word|ppt|xl)/tags/',
            r'^(?:word|ppt|xl)/glossary/',
            # View properties like view mode, last viewed slide etc
            r'^(?:word|ppt|xl)/viewProps\.xml$',
            # Additional presentation-wide properties like printing properties,
            # presentation show properties etc.
            r'^(?:word|ppt|xl)/presProps\.xml$',
            r'^(?:word|ppt|xl)/comments[0-9]*\.xml$',
            r'^(?:word|ppt|xl)/threadedComments/threadedComment[0-9]*\.xml$',
            r'^(?:word|ppt|xl)/commentsExtended\.xml$',
            r'^(?:word|ppt|xl)/commentsExtensible\.xml$',
            r'^(?:word|ppt|xl)/commentsIds\.xml$',
            # we have an allowlist in self.files_to_keep,
            # so we can trash everything else
            r'^(?:word|ppt|xl)/_rels/',
            r'docMetadata/LabelInfo\.xml$'
        }))

        if self.__fill_files_to_keep_via_content_types() is False:
            raise ValueError

    def __fill_files_to_keep_via_content_types(self) -> bool:
        """ There is a suer-handy `[Content_Types].xml` file
        in MS Office archives, describing what each other file contains.
        The self.content_types_to_keep member contains a type allowlist,
        so we're using it to fill the self.files_to_keep one.
        """
        with zipfile.ZipFile(self.filename) as zin:
            if '[Content_Types].xml' not in zin.namelist():
                return False
            xml_data = zin.read('[Content_Types].xml')

        self.content_types: dict[str, str] = dict()
        try:
            tree = ET.fromstring(xml_data)
        except ET.ParseError:
            return False
        for c in tree:
            if 'PartName' not in c.attrib or 'ContentType' not in c.attrib:  # pragma: no cover
                continue
            partname = c.attrib['PartName']
            # A conformant PartName is absolute, but crafted files might not be.
            if partname.startswith('/'):
                partname = partname[1:]
            content_type = c.attrib['ContentType']
            self.content_types[partname] = content_type
            if content_type not in self.content_types_to_keep:
                continue
            # A document-chosen PartName must not resurrect a part we
            # explicitly omit (e.g. people.xml or docProps/custom.xml relabelled
            # with a kept content type), so let the omit list win here.
            if any(o.search(partname) for o in self.files_to_omit):
                continue
            re_fname = re.compile('^' + re.escape(partname) + '$')
            self.files_to_keep.add(re_fname)  # type: ignore
        return True

    @staticmethod
    def __remove_rsid(full_path: str) -> bool:
        """ The method will remove "revision session ID".  We're using '}rsid'
        instead of proper parsing, since rsid can have multiple forms, like
        `rsidRDefault`, `rsidR`, `rsids`, …

        For more details, see
        - https://msdn.microsoft.com/en-us/library/office/documentformat.openxml.wordprocessing.previoussectionproperties.rsidrpr.aspx
        - https://blogs.msdn.microsoft.com/brian_jones/2006/12/11/whats-up-with-all-those-rsids/
        """
        try:
            tree, namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        # rsid tags and attributes live in the wordprocessingml namespace.
        if _OOXML_WORD_NS not in namespace.values():
            return True

        parent_map = _build_parent_map(tree)

        elements_to_remove = list()
        for item in tree.iterfind('.//', namespace):
            if '}rsid' in item.tag.strip().lower():  # rsid as tag
                elements_to_remove.append(item)
                continue
            for key in list(item.attrib.keys()):  # rsid as attribute
                if '}rsid' in key.lower():
                    del item.attrib[key]

        for element in elements_to_remove:
            parent_map[element].remove(element)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    @staticmethod
    def __remove_nsid(full_path: str) -> bool:
        """
        nsid are random identifiers that can be used to ease the merging of
        some components of a document.  They can also be used for
        fingerprinting.

        See the spec for more details: https://docs.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.nsid?view=openxml-2.8.1
        """
        try:
            tree, _namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        nsid_tag = '{%s}nsid' % _OOXML_WORD_NS
        elements_to_remove = [element for element in tree.iter()
                              if element.tag == nsid_tag]
        if not elements_to_remove:
            return True

        parent_map = _build_parent_map(tree)
        for element in elements_to_remove:
            parent_map[element].remove(element)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    @staticmethod
    def __remove_revisions(full_path: str) -> bool:
        try:
            tree, _namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        revision_names = {
            'del', 'ins', 'moveFrom', 'moveTo', 'moveFromRangeStart',
            'moveFromRangeEnd', 'moveToRangeStart', 'moveToRangeEnd',
            'cellIns', 'cellDel', 'cellMerge', 'rPrChange', 'pPrChange',
            'sectPrChange', 'tblPrChange', 'trPrChange', 'tcPrChange',
            'tblGridChange',
            'numberingChange', 'customXmlInsRangeStart',
            'customXmlInsRangeEnd', 'customXmlDelRangeStart',
            'customXmlDelRangeEnd', 'customXmlMoveFromRangeStart',
            'customXmlMoveFromRangeEnd', 'customXmlMoveToRangeStart',
            'customXmlMoveToRangeEnd'
        }
        namespace_prefix = '{%s}' % _OOXML_WORD_NS

        def _tag_local_name(tag: str) -> str:
            return tag.removeprefix(namespace_prefix)

        elements = [element for element in tree.iter()
                if element.tag.startswith(namespace_prefix) and
                _tag_local_name(element.tag) in revision_names]
        if not elements:
            return True  # No revisions are present

        parent_map = _build_parent_map(tree)

        elements_del = [element for element in elements if
                        _tag_local_name(element.tag) in {
                            'del', 'moveFrom', 'moveFromRangeStart',
                            'moveFromRangeEnd', 'moveToRangeStart',
                            'moveToRangeEnd', 'cellDel', 'cellMerge',
                            'rPrChange', 'pPrChange', 'sectPrChange',
                            'tblPrChange', 'trPrChange', 'tcPrChange',
                            'tblGridChange',
                            'numberingChange', 'customXmlInsRangeStart',
                            'customXmlInsRangeEnd', 'customXmlDelRangeStart',
                            'customXmlDelRangeEnd',
                            'customXmlMoveFromRangeStart',
                            'customXmlMoveFromRangeEnd',
                            'customXmlMoveToRangeStart',
                            'customXmlMoveToRangeEnd'}]
        for element in elements_del:
            parent_map[element].remove(element)

        elements_ins = [element for element in elements if
                        _tag_local_name(element.tag) in
                        {'ins', 'moveTo', 'cellIns'}]

        # Keep the children where the wrapper was. The index has to be the
        # element's position among its own siblings, not its position in a
        # walk of the whole tree, or the content lands at the end of the
        # paragraph and the sentence comes out reordered.
        for element in elements_ins:
            parent = parent_map[element]
            position = list(parent).index(element)
            for offset, children in enumerate(list(element)):
                parent.insert(position + offset, children)
            if element in parent:
                parent.remove(element)

        # Track-change wrappers are removed above, but revision metadata can
        # still remain on regular nodes as w:* attributes. Strip them to avoid
        # leaking editor identity and revision timestamps.
        revision_attributes = {'author', 'date', 'userId', 'initials', 'ed'}
        for element in tree.iter():
            for key in list(element.attrib):
                if not key.startswith(namespace_prefix):
                    continue
                local_name = key.removeprefix(namespace_prefix)
                if local_name in revision_attributes:
                    del element.attrib[key]

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    @staticmethod
    def __remove_comment_meta(full_path: str) -> bool:
        try:
            tree, _namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        namespace_prefix = '{%s}' % _OOXML_WORD_NS
        comment_tags = {
            namespace_prefix + 'commentRangeStart',
            namespace_prefix + 'commentRangeEnd',
            namespace_prefix + 'commentReference',
        }

        elements_del = [element for element in tree.iter()
                        if element.tag in comment_tags]
        if not elements_del:
            return True  # No comment meta tags are present

        parent_map = _build_parent_map(tree)
        for element in elements_del:
            parent_map[element].remove(element)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def __get_members_to_remove(self) -> set[str]:
        """ The set of members that `remove_all` will drop from the archive. """
        if self.__members_to_remove is not None:
            return self.__members_to_remove

        removed_fnames = set()
        with zipfile.ZipFile(self.filename) as zin:
            for fname in [item.filename for item in zin.infolist()]:
                for file_to_omit in self.files_to_omit:
                    if file_to_omit.search(fname):
                        matches = map(lambda r: r.search(fname), self.files_to_keep)
                        if any(matches):  # the file is in the allowlist
                            continue
                        removed_fnames.add(fname)
                        break
        self.__members_to_remove = removed_fnames
        return removed_fnames

    def __get_rels_members(self) -> dict[str, bytes]:
        """ The content of every `.rels` member, read in a single pass over
        the archive. """
        if self.__rels_members is None:
            with zipfile.ZipFile(self.filename) as zin:
                self.__rels_members = {name: zin.read(name)
                                       for name in zin.namelist()
                                       if name.endswith('.rels')}
        return self.__rels_members

    @staticmethod
    def __resolve_rel_target(base: str, target: str) -> str:
        """ Resolve a relationship `Target` (`../customXml/item1.xml`,
        `/word/styles.xml`, `media/image1.png`, `#_Toc42`, …) against `base`
        into a zip member name. Returns an empty string when the target is
        only a bookmark, not a part.

        Zip member names use forward slashes on every platform, hence
        posixpath rather than os.path.
        """
        target = target.partition('#')[0]  # `styles.xml#anchor` -> `styles.xml`
        if not target:
            return ''
        if target.startswith('/'):  # already relative to the package root
            return target.removeprefix('/')
        return posixpath.normpath(posixpath.join(base, target))

    def __dead_rel_ids(self, member_name: str) -> set[str]:
        """ The relationship ids of `member_name` that point at a part
        `remove_all` drops. """
        rels_name = posixpath.join(posixpath.dirname(member_name), '_rels',
                                   posixpath.basename(member_name) + '.rels')
        base = posixpath.dirname(member_name)
        dead: set[str] = set()
        content = self.__get_rels_members().get(rels_name)
        if content is None:
            return dead
        try:
            root = ET.fromstring(content)
        except ET.ParseError:  # pragma: no cover
            return dead
        members_to_remove = self.__get_members_to_remove()
        for item in root:
            if item.attrib.get('TargetMode') == 'External':
                continue
            name = self.__resolve_rel_target(base, item.attrib.get('Target', ''))
            if not name:
                continue
            if name in members_to_remove:
                dead.add(item.attrib['Id'])
        return dead

    def __remove_dead_rel_references(self, full_path: str, member_name: str) -> bool:
        """ Drop the `r:id`/`r:embed`/… attributes pointing at relationships
        that `__remove_rels_members` takes away, so that the part doesn't
        reference a relationship that no longer exists. """
        dead = self.__dead_rel_ids(member_name)
        if not dead:
            return True

        try:
            tree, _ = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        namespace = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
        changed = False
        for element in tree.iter():
            for key in [k for k, v in element.attrib.items()
                        if k.startswith(namespace) and v in dead]:
                del element.attrib[key]
                changed = True

        if changed:
            tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def __remove_rels_members(self, full_path: str, member_name: str) -> bool:
        """ Remove the dangling references from a `.rels` file, since MS Office
        doesn't like them.

        Relationship targets are resolved against the folder holding the
        `_rels` directory, so `word/_rels/document.xml.rels` pointing at
        `../customXml/item1.xml` refers to `customXml/item1.xml`.
        """
        try:
            tree, namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        if len(namespace.items()) != 1:  # pragma: no cover
            logging.getLogger(__name__).debug("Got several namespaces for Types: %s", namespace.items())

        members_to_remove = self.__get_members_to_remove()
        # the base is `word` for `word/_rels/document.xml.rels`,
        # and the package root for `_rels/.rels`
        base = posixpath.dirname(posixpath.dirname(member_name))

        root = tree.getroot()
        for item in root.findall('{%s}Relationship' % namespace['']):
            if item.attrib.get('TargetMode') == 'External':
                continue
            name = self.__resolve_rel_target(base, item.attrib['Target'])
            if not name:  # a link to a bookmark, not to a part
                continue
            if name in members_to_remove:
                root.remove(item)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def __remove_content_type_members(self, full_path: str) -> bool:
        """ The method will remove the dangling references
        form the [Content_Types].xml file, since MS office doesn't like them
        """
        try:
            tree, namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        if len(namespace.items()) != 1:  # pragma: no cover
            logging.getLogger(__name__).debug("Got several namespaces for Types: %s", namespace.items())

        members_to_remove = self.__get_members_to_remove()

        root = tree.getroot()
        for item in root.findall('{%s}Override' % namespace['']):
            name = item.attrib['PartName']
            # A conformant PartName is absolute, but crafted files might not be.
            if name.startswith('/'):
                name = name[1:]
            if name in members_to_remove:
                root.remove(item)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def _final_checks(self) -> bool:
        for k, v in self.__counters.items():
            if v and len(v) != max(v):
                # TODO: make this an error and return False
                # once the ability to correct the counters is implemented
                logging.warning("%s contains invalid %s: %s", self.filename, k, v)
                return True
        return True

    def __collect_counters(self, full_path: str):
        with open(full_path, encoding='utf-8') as f:
            content = f.read()
            # "relationship Id"
            for i in re.findall(r'(?:\s|r:)[iI][dD]="rId([0-9]+)"(?:\s|/)', content):
                self.__counters['rid'].add(int(i))
            # "connector for Non-visual property"
            for i in re.findall(r'<p:cNvPr id="([0-9]+)"', content):
                self.__counters['cNvPr'].add(int(i))

    @staticmethod
    def __randomize_creationId(full_path: str) -> bool:
        try:
            tree, namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        if _OOXML_POWERPOINT_2010_NS not in namespace.values():
            return True

        creation_id_tag = '{%s}creationId' % _OOXML_POWERPOINT_2010_NS
        for item in tree.iter():
            if item.tag == creation_id_tag:
                item.set('val', '%s' % random.randint(0, 2**32 - 1))
        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    @staticmethod
    def __randomize_sldMasterId(full_path: str) -> bool:
        try:
            tree, namespace = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        if _OOXML_PRESENTATION_NS not in namespace.values():
            return True

        sld_master_id_tag = '{%s}sldMasterId' % _OOXML_PRESENTATION_NS
        for item in tree.iter():
            if item.tag == sld_master_id_tag:
                # ECMA-376 ST_SlideMasterId only allows 2**31 to 2**32 - 1
                item.set('id', '%s' % random.randint(2**31, 2**32 - 1))
        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def _specific_cleanup(self, full_path: str, member_name: str = '') -> bool:
        # pylint: disable=too-many-return-statements,too-many-branches
        if os.stat(full_path).st_size == 0:  # Don't process empty files
            return True

        if not full_path.lower().endswith(('.xml', '.rels')):
            return True

        namespace_map = _read_namespace_declarations(full_path)

        if self.__randomize_creationId(full_path) is False:
            return False

        self.__collect_counters(full_path)

        if not member_name.endswith('.rels'):
            # the part might point at relationships that are about to go away
            if self.__remove_dead_rel_references(full_path, member_name) is False:  # pragma: no cover
                return False

        # The core/extended-properties parts carry document metadata; a crafted
        # [Content_Types].xml can point those content types at a non-canonical
        # PartName to dodge the path checks below, so match on the content type
        # first, keeping the canonical path as a fallback.
        content_type = self.content_types.get(member_name, '')
        core_properties = 'application/vnd.openxmlformats-package.core-properties+xml'
        extended_properties = 'application/vnd.openxmlformats-officedocument.extended-properties+xml'

        if full_path.endswith('/[Content_Types].xml'):
            # this file contains references to files that we might
            # remove, and MS Office doesn't like dangling references
            if self.__remove_content_type_members(full_path) is False:  # pragma: no cover
                return False
        elif content_type == extended_properties or full_path.endswith('/docProps/app.xml'):
            # This file must be present and valid,
            # so we're removing as much as we can.
            with open(full_path, 'wb') as f:
                f.write(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>')
                f.write(b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">')
                f.write(b'</Properties>')
        elif content_type == core_properties or full_path.endswith('/docProps/core.xml'):
            # This file must be present and valid,
            # so we're removing as much as we can.
            with open(full_path, 'wb') as f:
                f.write(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>')
                f.write(b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties">')
                f.write(b'</cp:coreProperties>')
        elif member_name.startswith('word/') and member_name.endswith('.xml'):
            # Revisions and comment anchors can occur in the document, notes,
            # headers and footers.
            if self.__remove_revisions(full_path) is False:
                return False  # pragma: no cover
            if self.__remove_comment_meta(full_path) is False:
                return False  # pragma: no cover
        elif member_name.endswith('.rels'):
            # similar to the above, but for the relationship files
            if self.__remove_rels_members(full_path, member_name) is False:  # pragma: no cover
                return False
        elif full_path.endswith('/ppt/tableStyles.xml'):  # pragma: no cover
            # This file must be present and valid,
            # so we're removing as much as we can.
            with open(full_path, 'wb') as f:
                f.write(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>')
                uid = str(uuid.uuid4()).encode('utf-8')
                f.write(b'<a:tblStyleLst def="{%s}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>' % uid)
        elif full_path.endswith('ppt/presentation.xml'):
            if self.__randomize_sldMasterId(full_path) is False:
                return False  # pragma: no cover

        if self.__remove_rsid(full_path) is False:
            return False  # pragma: no cover

        if self.__remove_nsid(full_path) is False:
            return False  # pragma: no cover

        try:
            _sort_xml_attributes(full_path, namespace_map)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        # This is awful, I'm sorry.
        #
        # Microsoft Office isn't happy when we have the `mc:Ignorable`
        # tag containing namespaces that aren't present in the xml file,
        # so instead of trying to remove this specific tag with etree,
        # we're removing it, with a regexp.
        #
        # Since we're the ones producing this file, via the call to
        # _sort_xml_attributes, there won't be any "funny tricks".
        # Worst case, the tag isn't present, and everything is fine.
        #
        # see: https://docs.microsoft.com/en-us/dotnet/framework/wpf/advanced/mc-ignorable-attribute
        with open(full_path, 'rb') as f:
            text = f.read()
            out = re.sub(b'mc:Ignorable="[^"]*"', b'', text, count=1)
        with open(full_path, 'wb') as f:
            f.write(out)

        return True

    def _specific_get_meta(self, full_path: str, file_path: str) -> dict[str, Any]:
        """
        Yes, I know that parsing xml with regexp ain't pretty,
        be my guest and fix it if you want.
        """
        if not file_path.startswith('docProps/') or not file_path.endswith('.xml'):
            return {}

        with open(full_path, encoding='utf-8') as f:
            try:
                results = re.findall(r"<(.+)>(.+)</\1>", f.read(), re.IGNORECASE | re.MULTILINE)
                return {k: v for (k, v) in results}
            except (TypeError, UnicodeDecodeError):
                # We didn't manage to parse the xml file
                return {file_path: 'harmful content', }


class LibreOfficeParser(ZipParser):
    mimetypes = {
        'application/vnd.oasis.opendocument.chart',
        'application/vnd.oasis.opendocument.formula',
        'application/vnd.oasis.opendocument.graphics',
        'application/vnd.oasis.opendocument.image',
        'application/vnd.oasis.opendocument.presentation',
        'application/vnd.oasis.opendocument.spreadsheet',
        'application/vnd.oasis.opendocument.text',
    }

    def __init__(self, filename):
        super().__init__(filename)

        self.files_to_keep = set(map(re.compile, {  # type: ignore
            r'^META-INF/manifest\.xml$',
            r'^(?:Object\s\d+/)?content\.xml$',
            r'^manifest\.rdf$',
            r'^mimetype$',
            r'^(?:Object\s\d+/)?styles\.xml$',
        }))
        self.files_to_omit = set(map(re.compile, {  # type: ignore
            r'^ObjectReplacements/',
            r'meta\.xml$',
            r'^layout-cache$',
            r'^Configurations2/',
            r'^Thumbnails/',
            # settings.xml holds window geometry, the last cursor position,
            # printer and database names, and a per-release set of config keys
            # that fingerprints the producing application; ODF makes it optional.
            r'^settings\.xml$',
        }))

    @staticmethod
    def __remove_revisions(full_path: str) -> bool:
        try:
            tree, _namespace = _parse_xml(full_path)
        except ET.ParseError as e:
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        root = tree.getroot()
        parent_map = _build_parent_map(root)

        # Tracked changes live under `office:text` (text documents) as
        # `text:tracked-changes` and under `office:spreadsheet` as
        # `table:tracked-changes`; either way the container carries the deleted
        # content and its authorship. The in-body `change`/`change-start`/
        # `change-end` markers and any stray `office:change-info` reference
        # change ids that no longer exist once the container is gone.
        revision_tags = {
            '{%s}tracked-changes' % _ODF_TEXT_NS,
            '{%s}tracked-changes' % _ODF_TABLE_NS,
            '{%s}change-info' % _ODF_OFFICE_NS,
            '{%s}change' % _ODF_TEXT_NS,
            '{%s}change-start' % _ODF_TEXT_NS,
            '{%s}change-end' % _ODF_TEXT_NS,
        }
        # The inline `change`/`change-start`/`change-end` markers carry the
        # inserted and surrounding document text in their tail, which
        # `_remove_element_keeping_tail` preserves.
        for element in [e for e in root.iter() if e.tag in revision_tags]:
            parent = parent_map.get(element)
            if parent is not None:
                _remove_element_keeping_tail(parent, element)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def __get_kept_files(self) -> set[str]:
        """ Return the names of the files that `remove_all` will write to the
        cleaned package, using the same allowlist/denylist as `remove_all`. """
        kept: set[str] = set()
        with zipfile.ZipFile(self.filename) as zin:
            for item in zin.infolist():
                if item.is_dir():
                    continue
                keep = any(map(lambda r: r.search(item.filename), self.files_to_keep))
                if not keep:
                    continue
                omit = any(map(lambda r: r.search(item.filename), self.files_to_omit))
                if omit:
                    continue
                kept.add(item.filename)
        return kept

    @staticmethod
    def __in_package(path: str, files: set[str]) -> bool:
        """ Return True if the manifest entry `path` points to something in
        the package: a file has to be in `files`, and a folder (its path ends
        with `/`, e.g. `Pictures/`) has to contain at least one of them. """
        if path.endswith('/'):
            for f in files:
                if os.path.commonpath([path]) == os.path.commonpath([path, f]):
                    return True
        else:
            for f in files:
                if f == path:
                    return True
        return False

    def __remove_manifest_members(self, full_path: str) -> bool:
        """ Remove from `META-INF/manifest.xml` the entries for files that
        aren't in the cleaned package, since the manifest must have an entry
        for each file of the package, and only those: see section
        "3.2 Manifest" of the ODF 1.2 specification, part 3 (Packages):
        https://docs.oasis-open.org/office/v1.2/os/OpenDocument-v1.2-os-part3.html """
        try:
            tree, _ = _parse_xml(full_path)
        except ET.ParseError as e:  # pragma: no cover
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        kept = self.__get_kept_files()
        full_path_attr = '{%s}full-path' % _ODF_MANIFEST_NS

        root = tree.getroot()
        for entry in root.findall('{%s}file-entry' % _ODF_MANIFEST_NS):
            path = entry.attrib.get(full_path_attr, '')
            if path in ('', '/'):  # the package itself
                continue
            if self.__in_package(path, kept):
                continue
            root.remove(entry)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    @staticmethod
    def __remove_annotations(full_path: str) -> bool:
        try:
            tree, _namespace = _parse_xml(full_path)
        except ET.ParseError as e:
            logging.error("Unable to parse %s: %s", full_path, e)
            return False

        root = tree.getroot()
        parent_map = _build_parent_map(root)

        # Comments are stored inline as an `office:annotation` (holding the
        # author, date, initials and the comment body) paired with an
        # `office:annotation-end` marker. Drop both entirely, like the MS
        # Office parser does; the commented-on document text lives in their
        # tail and is preserved by `_remove_element_keeping_tail`.
        annotation_tags = {
            '{%s}annotation' % _ODF_OFFICE_NS,
            '{%s}annotation-end' % _ODF_OFFICE_NS,
        }
        for element in [e for e in root.iter() if e.tag in annotation_tags]:
            parent = parent_map.get(element)
            if parent is not None:
                _remove_element_keeping_tail(parent, element)

        tree.write(full_path, xml_declaration=True, encoding='utf-8')
        return True

    def _specific_cleanup(self, full_path: str, member_name: str = '') -> bool:
        if os.stat(full_path).st_size == 0:  # Don't process empty files
            return True

        if os.path.basename(full_path).endswith('.xml'):
            namespace_map = _read_namespace_declarations(full_path)
            # Tracked changes live in the body (`content.xml`, including an
            # embedded `Object N/content.xml`); comments can additionally live
            # in headers and footers, which are stored in `styles.xml`.
            if os.path.basename(full_path) in ('content.xml', 'styles.xml'):
                if self.__remove_revisions(full_path) is False:
                    return False
                if self.__remove_annotations(full_path) is False:
                    return False
            elif member_name == 'META-INF/manifest.xml':
                if self.__remove_manifest_members(full_path) is False:
                    return False  # pragma: no cover

            try:
                _sort_xml_attributes(full_path, namespace_map)
            except ET.ParseError as e:
                logging.error("Unable to parse %s: %s", full_path, e)
                return False
        return True

    def _specific_get_meta(self, full_path: str, file_path: str) -> dict[str, Any]:
        """
        Yes, I know that parsing xml with regexp ain't pretty,
        be my guest and fix it if you want.
        """
        if file_path != 'meta.xml':
            return {}
        with open(full_path, encoding='utf-8') as f:
            try:
                results = re.findall(r"<((?:meta|dc|cp).+?)[^>]*>(.+)</\1>", f.read(), re.IGNORECASE|re.MULTILINE)
                return {k:v for (k, v) in results}
            except (TypeError, UnicodeDecodeError):  # We didn't manage to parse the xml file
                # We didn't manage to parse the xml file
                return {file_path: 'harmful content', }
