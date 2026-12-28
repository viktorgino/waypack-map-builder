"""Reads some objects of an extract with the program osmium, in its text format OPL: https://osmcode.org/opl-file-format/"""

import re
import subprocess


def _unescape(text):
    return re.sub("%([0-9a-f]+)%", lambda found: chr(int(found[1], 16)), text)


def objects(extract, *filters, alone=False):
    """
    :param filters: which objects, as `osmium tags-filter` wants them. What they consist of comes as well.
    :param alone: without what they consist of, which is much faster
    :return: generator of (n, w or r, id, tags, the other fields by their first letter): first the nodes, then the ways,
             then the relations
    """
    command = ["osmium", "tags-filter", "--no-progress", *(["--omit-referenced"] if alone else []),
               "-f", "opl,add_metadata=false", "-o", "-", extract, *filters]  # fmt: skip
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
        for text in process.stdout:
            first, *others = text.rstrip("\n").split(" ")
            fields = {field[0]: field[1:] for field in others if field}
            tags = {}
            if fields.get("T"):
                tags = dict(map(_unescape, tag.split("=", 1)) for tag in fields["T"].split(","))
            yield first[0], int(first[1:]), tags, fields
    if process.returncode != 0:
        raise SystemExit("osmium can't read the extract")


def position(fields):
    """Of a node, in millionths of a degree, or None if the extract doesn't have it"""
    return (round(float(fields["y"]) * 1e6), round(float(fields["x"]) * 1e6)) if fields.get("x") else None


def nodes_of(fields):
    """The ids of the nodes of a way"""
    return [int(node[1:]) for node in fields.get("N", "").split(",") if node]


def members_of(fields):
    """The members of a relation as (n, w or r, id, role)"""
    ret = []
    for member in filter(None, fields.get("M", "").split(",")):
        ref, _, role = member.partition("@")
        ret.append((ref[0], int(ref[1:]), _unescape(role)))
    return ret
