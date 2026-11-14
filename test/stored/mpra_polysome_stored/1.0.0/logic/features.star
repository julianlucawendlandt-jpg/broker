# Leader properties of the polysome MPRA adapter, as data.adapters.mpra.orf_classes computes
# them. The CDS starts right after the leader.

def orf_classes(seq):
    """Which kinds of upstream ATG the leader holds: uaug any ATG; uorf an ATG with an in-frame
    stop inside the leader; uaug_oof / uaug_if an ATG without one, out of / in frame with the
    CDS."""
    n = len(seq)
    out = {"uaug": False, "uorf": False, "uaug_oof": False, "uaug_if": False}
    for j in range(n - 2):
        if seq[j:j + 3] != "ATG":
            continue
        out["uaug"] = True
        if any([seq[k:k + 3] in STOP_CODONS for k in range(j + 3, n - 2, 3)]):
            out["uorf"] = True
        elif (n - j) % 3 == 0:
            out["uaug_if"] = True
        else:
            out["uaug_oof"] = True
    return out

def uaug(unit):
    return orf_classes(unit["seq"])["uaug"]

def uorf(unit):
    return orf_classes(unit["seq"])["uorf"]

def uaug_oof(unit):
    return orf_classes(unit["seq"])["uaug_oof"]

def uaug_if(unit):
    return orf_classes(unit["seq"])["uaug_if"]

def gc_content(unit):
    return gc(unit["seq"])

def mfe(unit):
    return fold_mfe(unit["seq"])
