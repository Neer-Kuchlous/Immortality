% Template: Vessel Optimization
\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{Document}

% Use LuaLaTeX as the default compiler.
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
% Toc
\definecolor{ContentsBlue}{HTML}{0077BB}
\setkomafont{sectionentry}{\sffamily\bfseries}
\setkomafont{sectionentrypagenumber}{\rmfamily\bfseries}
\hypersetup{
    colorlinks=true,
    linkcolor=ContentsBlue,
    linktoc=section
  }
% Page Stamps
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
% Section style
\renewcommand*{\sectionformat}{%
  {\color{purple}\S\thesection}\enskip
}
\renewcommand*{\subsectionformat}{%
  {\color{purple}\S\thesubsection}\enskip
}
\renewcommand*{\subsubsectionformat}{%
  {\color{purple}\S\thesubsubsection}\enskip
}

% A short aside: grey panel with a coloured left rule, starting with "Note."
\RequirePackage{tcolorbox}
\newtcolorbox{note}{colback=gray!6, colframe=purple!70!black, boxrule=0pt,
  leftrule=2pt, arc=0pt, outer arc=0pt, left=7pt, right=7pt, top=5pt, bottom=5pt,
  before skip=8pt, after skip=10pt, fontupper=\small,
  before upper={\textbf{Note.}\enskip}}

\endinput
