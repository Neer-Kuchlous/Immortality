"""Export database text and generate its LaTeX interface for each build."""
from contextlib import closing
from pathlib import Path
import sqlite3

from templates import write_if_changed

DATA = Path(__file__).resolve().parents[1]

# Compiler-owned TeX/Lua interface. Documents continue to use \usepackage{Content}.
CONTENT_PACKAGE = r'''\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{Content}[2026/11/03 Database content interface]

% Load after the document explicitly imports generated macros.sty. Compile with LuaLaTeX.
% The build step must export a Lua file returning:
% { nuggets = { ["lowercase-uuid"] = {
%     type = "knowledge" or "idea" or "problem", name = "...", body = "..."
% } } }
% Names are plain text; bodies are trusted LaTeX markup.
% This package reads the export only; it never opens or modifies content.db.
\RequirePackage{iftex}
\ifLuaTeX\else
  \PackageError{Content}{LuaLaTeX is required}{Compile using LuaLaTeX.}
  \expandafter\endinput
\fi
\RequirePackage{luacode}

% Override in the preamble if the build supplies a different export path.
\newcommand{\ContentDataFile}{content-data.lua}

% Formatting remains the responsibility of the document class.
\newcommand{\ContentRenderKnowledge}[2]{%
  \ifdefined\knowledge
    \knowledge{#1}{#2}%
  \else
    \PackageError{Content}{Missing formatting command: knowledge}%
      {Define the two-argument knowledge command in your document class.}%
  \fi
}
\newcommand{\ContentRenderProblem}[2]{%
  \ifdefined\problem
    \problem{#1}{#2}%
  \else
    \PackageError{Content}{Missing formatting command: problem}%
      {Define the two-argument problem command in your document class.}%
  \fi
}
\newcommand{\ContentRenderIdea}[2]{%
  \ifdefined\ideas
    \ideas{#1}{#2}%
  \else
    \PackageError{Content}{Missing formatting command: ideas}%
      {Define the two-argument ideas command in your document class.}%
  \fi
}

% Solutions retain ordinary text and embedded \steps commands in their body.
\newcommand{\ContentRenderSolution}[2]{%
  \par\noindent\textbf{Solution.}\par
  #2\par
}

\begin{luacode*}
ImmortalityContent = {}
local cache = {}
local renderers = {
  knowledge = "ContentRenderKnowledge",
  problem = "ContentRenderProblem",
  idea = "ContentRenderIdea"
}
local escapes = {
  ["\\"] = "\\textbackslash{}", ["{"] = "\\{", ["}"] = "\\}",
  ["$"] = "\\$", ["&"] = "\\&", ["#"] = "\\#", ["_"] = "\\_",
  ["%"] = "\\%", ["~"] = "\\textasciitilde{}", ["^"] = "\\textasciicircum{}"
}
local function fail(message)
  tex.error("Content: " .. message, {
    "Check the database export, UUID, and document formatting commands."
  })
end
function ImmortalityContent.render(id, filename, collection)
  id = id:lower()
  if not id:match("^%x%x%x%x%x%x%x%x%-%x%x%x%x%-%x%x%x%x%-%x%x%x%x%-%x%x%x%x%x%x%x%x%x%x%x%x$") then
    fail("Invalid content UUID: " .. id)
    return
  end
  local data = cache[filename]
  if not data then
    local path = kpse.find_file(filename) or filename
    local ok, result = pcall(dofile, path)
    if not ok then
      fail("Cannot load export " .. filename .. ": " .. tostring(result))
      return
    end
    if type(result) ~= "table" or type(result.nuggets) ~= "table" then
      fail("Export must return a table containing a nuggets table")
      return
    end
    data = result
    cache[filename] = data
  end
  local rows = data[collection]
  local row = type(rows) == "table" and rows[id]
  if type(row) ~= "table" then
    fail("Record not found in " .. collection .. ": " .. id)
    return
  end
  local renderer = collection == "solutions" and "ContentRenderSolution" or renderers[row.type]
  if not renderer or type(row.name) ~= "string" or type(row.body) ~= "string" then
    fail("Invalid content record: " .. id)
    return
  end
  local name = row.name:gsub(".", function(char) return escapes[char] or char end)
  -- Emit actual input lines: sprint would collapse line boundaries and let a
  -- TeX percent comment swallow the remainder of a multi-line database body.
  local source = "\\" .. renderer .. "{" .. name .. "}{" .. row.body .. "\n}\n"
  for line in source:gmatch("(.-)\n") do
    tex.print(line)
  end
end
\end{luacode*}

\newcommand{\nugget}[1]{%
  \directlua{ImmortalityContent.render(
    "\luaescapestring{#1}", "\luaescapestring{\ContentDataFile}", "nuggets")}%
}

\newcommand{\solutionentry}[1]{%
  \directlua{ImmortalityContent.render(
    "\luaescapestring{#1}", "\luaescapestring{\ContentDataFile}", "solutions")}%
}

\endinput
'''


def export_package(destination):
    write_if_changed(destination, CONTENT_PACKAGE)


def export_content(destination):
    """Export one read-only SQLite snapshot as a Lua table, preserving TeX text."""
    def quote(value):
        return '"' + ''.join(
            '\\' + char if char in ('"', '\\') else
            f'\\{ord(char):03d}' if ord(char) < 32 else char
            for char in value
        ) + '"'

    parts = ['return {\n']
    uri = (DATA / 'db' / 'content.db').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        # Raw (competition and book) content shares the document-facing UUID collections.
        for table, identifier, raw in (('nuggets', 'nugget_id', 'raw_problems'),
                                       ('solutions', 'solution_id', 'raw_solutions')):
            parts.append(table + ' = {\n')
            seen = set()
            for row in db.execute(f'SELECT * FROM {table} UNION ALL SELECT * FROM {raw} ORDER BY {identifier}'):
                key = row[identifier].lower()
                if key in seen:
                    raise ValueError(f'Duplicate content UUID across {table} partitions: {key}')
                seen.add(key)
                # figure_ids (schema 31) is relationship metadata, not text to render.
                fields = ', '.join('[' + quote(key) + '] = ' + quote(row[key])
                                   for key in row.keys() if key != 'figure_ids')
                parts.append('[' + quote(row[identifier].lower()) + '] = {' + fields + '},\n')
            parts.append('},\n')
    parts.append('}\n')
    content = ''.join(parts)
    # A persistent latexmk session must not see an unchanged export as a new
    # dependency on every compiler pass.
    write_if_changed(destination, content)

