% Template: Document
\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{Document}

% Compile with LuaLaTeX.
\LoadClass{scrartcl}

% Packages
\RequirePackage{fontspec}
\RequirePackage[british]{babel}
\RequirePackage[svgnames,dvipsnames]{xcolor}
\RequirePackage{hyperref}
\RequirePackage[
  margin=1in,
  includefoot,
]{geometry}
\RequirePackage[headsepline]{scrlayer-scrpage}
% Contents and link styling.
\definecolor{ContentsBlue}{HTML}{0077BB}
\setkomafont{sectionentry}{\sffamily\bfseries}
\setkomafont{sectionentrypagenumber}{\rmfamily\bfseries}
\hypersetup{
    colorlinks=true,
    linkcolor=ContentsBlue,
    linktoc=section
  }
% Headers: section left, authors right; page number below.
\clearpairofpagestyles

\automark{section}
\renewcommand{\sectionmarkformat}{}
\setkomafont{pageheadfoot}{\normalfont}
\setkomafont{pagehead}{\small}

\ihead{\textbf{\leftmark}}
\ohead{\ifdefined\DocumentAuthors\DocumentAuthors\fi}
\cfoot*{\pagemark}
\pagestyle{scrheadings}

\AtBeginDocument{\thispagestyle{plain.scrheadings}}
% Prefix section numbers with a purple section sign.
\renewcommand*{\sectionformat}{%
  {\color{purple}\S\thesection}\enskip
}
\renewcommand*{\subsectionformat}{%
  {\color{purple}\S\thesubsection}\enskip
}
\renewcommand*{\subsubsectionformat}{%
  {\color{purple}\S\thesubsubsection}\enskip
}

\endinput
