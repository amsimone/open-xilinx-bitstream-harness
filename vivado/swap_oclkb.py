#!/usr/bin/env python3
"""Rewrite ROUTE strings so that every ILOGIC OCLKB pin takes the other of its two sources: <routes in> <routes out>.

Lines are "net<TAB>route". Used by swap_oclkb.tcl to test whether the choice between IOI_OCLK and IOI_OCLKM is stored.
"""

import re
import sys


def parse(tokens):
    chain = []
    while tokens and tokens[0] != "}":
        token = tokens.pop(0)
        if token == "{":
            chain.append(parse(tokens))
            tokens.pop(0)
        else:
            chain.append(token)
    return chain


def tree(chain):
    """A chain is a node, then branches in braces, then the rest of the main line."""
    node, children = [re.sub(r"^<\d+>", "", chain[0]), []], []
    rest = chain[1:]
    while rest and isinstance(rest[0], list):
        children.append(tree(rest.pop(0)))
    if rest:
        children.append(tree(rest))
    node[1] = children
    return node


def text(node):
    name, children = node
    return " ".join([name] + ["{ " + text(child) + " }" for child in children[:-1]] + [text(child) for child in children[-1:]])


def swap(node, moved):
    for child in list(node[1]):
        found = re.fullmatch(r"(.*)/IOI_(OCLKM?)_(\d)", child[0])
        if found:
            tile, wire, half = found.groups()
            pins = [leaf for leaf in child[1] if leaf[0] == f"{tile}/IOI_ILOGIC{half}_OCLKB"]
            if pins and (tile, half) not in moved:
                other = f"{tile}/IOI_{'OCLK' if wire == 'OCLKM' else 'OCLKM'}_{half}"
                home = next((c for c in node[1] if c[0] == other), None)
                if home is None:
                    home = [other, []]
                    node[1].append(home)
                child[1].remove(pins[0])
                home[1].append(pins[0])
                if not child[1]:
                    node[1].remove(child)
                moved.add((tile, half))
        swap(child, moved)


lines, total = [], set()
for line in open(sys.argv[1]):
    net, route = line.rstrip("\n").split("\t")
    chain, moved = parse(route.replace("{", " { ").replace("}", " } ").split()), set()
    root = tree(chain[0] if isinstance(chain[0], list) else chain)
    swap(root, moved)
    total |= moved
    if moved:
        lines.append(f"{net}\t{{ {text(root)} }}")
open(sys.argv[2], "w").write("\n".join(lines) + "\n")
print("SWAPPED", len(total))
