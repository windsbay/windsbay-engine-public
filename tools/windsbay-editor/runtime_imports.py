"""Read the two PE x64 import directories without loading the input DLLs."""
from hashlib import sha256
import re
from struct import calcsize, unpack_from


_LEGACY=re.compile(r"(?:d3d8|d3d9|ddraw|d3dimm|d3dx9(?:_[0-9]+)?)\.dll",re.I)
_MAX_IMAGE=128*1024*1024


def read_imports(data):
    def require(ok):
        if not ok:
            raise ValueError("Invalid or unsupported x64 PE import layout")

    def get(fmt,offset):
        require(0<=offset<=len(data)-calcsize("<"+fmt))
        return unpack_from("<"+fmt,data,offset)

    require(data[:2]==b"MZ")
    pe,=get("I",60)
    require(pe>=64 and data[pe:pe+4]==b"PE\0\0")
    machine,count,_,_,_,opt_size,_=get("HHIIIHH",pe+4)
    optional=pe+24
    require(machine==0x8664 and 0<count<=96 and opt_size>=112)
    require(get("H",optional)==(0x20b,))
    base,=get("Q",optional+24)
    headers,=get("I",optional+60)
    directories,=get("I",optional+108)
    section_start=optional+opt_size
    require(directories<=(opt_size-112)//8 and section_start+40*count<=headers<=len(data))
    sections=[]
    for pos in range(section_start,section_start+40*count,40):
        _,rva,size,raw=get("IIII",pos+8)
        if size:
            require(rva>=headers and raw>=headers and raw+size<=len(data))
            sections.append((rva,size,raw))

    def resolve(rva,size):
        candidates=[(start+int(rva-va),length-(rva-va)) for va,length,start in sections
                    if va<=rva<va+length]
        if 0<rva<headers:
            candidates.append((rva,headers-rva))
        require(len(candidates)==1 and 0<size<=candidates[0][1])
        return candidates[0]

    def names(index,stride):
        if directories<=index:
            return []
        rva,size=get("II",optional+112+8*index)
        if not rva and not size:
            return []
        require(stride<=size and size//stride<=4096)
        start,_=resolve(rva,size)
        result=set()
        for pos in range(start,start+size-stride+1,stride):
            fields=get("I"*(stride//4),pos)
            if not any(fields):
                return sorted(result)
            if index==13:
                flags,name=fields[:2]
                require(flags in (0,1))
                if flags==0:
                    name-=base
            else:
                name=fields[3]
            start_name,available=resolve(name,1)
            end=data.find(b"\0",start_name,start_name+min(available,256))
            require(end>start_name)
            key=data[start_name:end].decode("ascii").lower()
            require(re.fullmatch(r"[a-z0-9][a-z0-9._-]*\.dll",key) is not None)
            result.add(key)
        raise ValueError("PE import directory has no terminator")

    return {"ordinary":names(1,20),"delay":names(13,32)}


def audit_runtime_member(path,*,engine=False):
    with path.open("rb") as stream:
        data=stream.read(_MAX_IMAGE+1)
    if len(data)>_MAX_IMAGE:
        raise ValueError(f"PE exceeds the editor export audit size limit: {path.name}")
    try:
        table=read_imports(data)
    except ValueError as error:
        raise ValueError(f"{path.name}: {error}") from error
    imported=set().union(*table.values())
    for directory,keys in table.items():
        bad=[key for key in keys if _LEGACY.fullmatch(key)]
        if bad:
            raise ValueError(f"D3D11-only export rejects {path.name} {directory} imports: "+", ".join(bad))
    if engine and "d3d11.dll" not in imported:
        raise ValueError(f"D3D11-only export requires a d3d11.dll import in {path.name}")
    # The export compares this audit digest to its manifest and subsequently
    # to the bytes streamed into the ZIP, so a moving build cannot evade it.
    return {"sha256":sha256(data).hexdigest(),"size":len(data),"imports":table}
