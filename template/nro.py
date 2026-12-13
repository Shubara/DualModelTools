"""Pack the ELF layout emitted by plugin.ld as an ARM32 Forge NRO."""
import struct

PAGE = 4096


def align(n):
    return (n + PAGE - 1) & -PAGE


def to_nro(elf):
    ident, _, machine, _, _, phoff, shoff, _, _, phsize, phnum, shsize, shnum, str_index = struct.unpack_from(
        "<16sHHIIIIIHHHHHH", elf
    )
    if ident[:7] != b"\x7fELF\x01\x01\x01" or machine != 40:
        raise ValueError("Expected an ARM32 little-endian ELF")
    programs = [struct.unpack_from("<8I", elf, phoff + phsize * i) for i in range(phnum)]
    segments = [p for p in programs if p[0] == 1]
    if [p[6] for p in segments] != [5, 4, 6]:
        raise ValueError("Expected text, read-only data and writable data in that order")
    end = 0
    for _, offset, vaddr, _, size, _, _, _ in segments:
        if vaddr != end or offset + size > len(elf):
            raise ValueError("Unexpected segment layout")
        end += align(size)
    nro = bytearray(end)
    for i, (_, offset, vaddr, _, size, _, _, _) in enumerate(segments):
        nro[vaddr : vaddr + size] = elf[offset : offset + size]
        struct.pack_into("<II", nro, 0x20 + i * 8, vaddr, align(size))
    mod0, = struct.unpack_from("<I", nro, 4)
    if nro[mod0 : mod0 + 4] != b"MOD0":
        raise ValueError("Missing MOD0 header")
    struct.pack_into("<4sIII", nro, 0x10, b"NRO0", 0, len(nro), 0)
    data = segments[-1]
    struct.pack_into("<I", nro, 0x38, align(max(0, data[5] - align(data[4]))))
    sections = [struct.unpack_from("<10I", elf, shoff + shsize * i) for i in range(shnum)]
    names = sections[str_index]
    table = elf[names[4] : names[4] + names[5]]
    addresses = {table[s[0] : table.index(b"\0", s[0])]: (s[3], s[5]) for s in sections}
    for offset, name in ((0x70, b".dynstr"), (0x78, b".dynsym")):
        struct.pack_into("<II", nro, offset, *addresses[name])
    return nro
