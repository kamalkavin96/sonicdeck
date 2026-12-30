"""Native catalog view populated from the database registry, never directly from JSON."""
REVISION=''
LANGUAGE_NAMES={}
FILES={}
GROUPS={}
LANGUAGE_GROUPS={}
CATALOG={}
def configure(registry):
    global REVISION,LANGUAGE_NAMES,FILES,GROUPS,LANGUAGE_GROUPS,CATALOG
    a=registry.artifacts
    groups={m['id']:{**a['groups'][m['id']],'name':m['name']} for m in registry.models('tinyasr')}
    language_groups={}
    for gid,g in groups.items():
        for code in g['languages']:language_groups.setdefault(code,[]).append(gid)
    for code,gids in language_groups.items():gids.sort(key=lambda g:(g!=code,len(groups[g]['languages'])))
    names={code:a['language_names'][code] for code in language_groups}
    REVISION=a['revision'];FILES=a['files'];LANGUAGE_NAMES=names;GROUPS=groups;LANGUAGE_GROUPS=language_groups
    CATALOG={code:(names[code],groups[gids[0]]['file']) for code,gids in language_groups.items()}
