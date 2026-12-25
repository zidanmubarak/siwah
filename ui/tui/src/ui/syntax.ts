import { normalizeLanguage } from "./prism"

export type SyntaxKind =
  | "text"
  | "keyword"
  | "string"
  | "comment"
  | "number"
  | "function"
  | "type"
  | "punctuation"

export type SyntaxSegment = { text: string; kind: SyntaxKind }

const pythonKeywords = new Set([
  "and",
  "as",
  "assert",
  "async",
  "await",
  "break",
  "class",
  "continue",
  "def",
  "del",
  "elif",
  "else",
  "except",
  "False",
  "finally",
  "for",
  "from",
  "global",
  "if",
  "import",
  "in",
  "is",
  "lambda",
  "None",
  "nonlocal",
  "not",
  "or",
  "pass",
  "raise",
  "return",
  "True",
  "try",
  "while",
  "with",
  "yield",
  "match",
  "case",
])

const jsKeywords = new Set([
  "abstract",
  "as",
  "async",
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "debugger",
  "declare",
  "default",
  "delete",
  "do",
  "else",
  "enum",
  "export",
  "extends",
  "false",
  "finally",
  "for",
  "from",
  "function",
  "if",
  "implements",
  "import",
  "in",
  "infer",
  "instanceof",
  "interface",
  "keyof",
  "let",
  "namespace",
  "new",
  "null",
  "of",
  "private",
  "protected",
  "public",
  "readonly",
  "return",
  "satisfies",
  "static",
  "super",
  "switch",
  "this",
  "throw",
  "true",
  "try",
  "type",
  "typeof",
  "undefined",
  "var",
  "void",
  "while",
  "with",
  "yield",
])

const jsonKeywords = new Set(["true", "false", "null"])

const bashKeywords = new Set([
  "alias",
  "break",
  "case",
  "continue",
  "declare",
  "do",
  "done",
  "elif",
  "else",
  "esac",
  "eval",
  "exec",
  "exit",
  "export",
  "fi",
  "for",
  "function",
  "if",
  "in",
  "local",
  "readonly",
  "return",
  "select",
  "set",
  "shift",
  "source",
  "then",
  "time",
  "trap",
  "typeset",
  "unset",
  "until",
  "while",
])

const goKeywords = new Set([
  "break",
  "case",
  "chan",
  "const",
  "continue",
  "default",
  "defer",
  "else",
  "fallthrough",
  "for",
  "func",
  "go",
  "goto",
  "if",
  "import",
  "interface",
  "map",
  "package",
  "range",
  "return",
  "select",
  "struct",
  "switch",
  "type",
  "var",
])

const rustKeywords = new Set([
  "as",
  "async",
  "await",
  "break",
  "const",
  "continue",
  "crate",
  "dyn",
  "else",
  "enum",
  "extern",
  "false",
  "fn",
  "for",
  "if",
  "impl",
  "in",
  "let",
  "loop",
  "match",
  "mod",
  "move",
  "mut",
  "pub",
  "ref",
  "return",
  "self",
  "Self",
  "static",
  "struct",
  "super",
  "trait",
  "true",
  "type",
  "unsafe",
  "use",
  "where",
  "while",
])

const cFamilyKeywords = new Set([
  "abstract",
  "auto",
  "bool",
  "boolean",
  "break",
  "byte",
  "case",
  "catch",
  "char",
  "class",
  "const",
  "constexpr",
  "continue",
  "default",
  "define",
  "delete",
  "do",
  "double",
  "elif",
  "else",
  "endif",
  "enum",
  "error",
  "explicit",
  "export",
  "extern",
  "false",
  "final",
  "finally",
  "float",
  "for",
  "friend",
  "goto",
  "if",
  "ifdef",
  "ifndef",
  "implements",
  "import",
  "include",
  "inline",
  "int",
  "interface",
  "line",
  "long",
  "mutable",
  "namespace",
  "new",
  "noexcept",
  "null",
  "nullptr",
  "operator",
  "override",
  "package",
  "pragma",
  "private",
  "protected",
  "public",
  "register",
  "return",
  "short",
  "signed",
  "sizeof",
  "static",
  "struct",
  "super",
  "switch",
  "synchronized",
  "template",
  "this",
  "throw",
  "throws",
  "true",
  "try",
  "typedef",
  "typename",
  "undef",
  "union",
  "unsigned",
  "using",
  "virtual",
  "void",
  "volatile",
  "while",
])

const cssKeywords = new Set([
  "charset",
  "container",
  "font-face",
  "from",
  "import",
  "keyframes",
  "layer",
  "media",
  "namespace",
  "page",
  "property",
  "scope",
  "supports",
  "to",
])

const pythonTypes = new Set([
  "bool",
  "bytearray",
  "bytes",
  "complex",
  "dict",
  "float",
  "frozenset",
  "int",
  "list",
  "object",
  "range",
  "set",
  "str",
  "tuple",
])

const jsPrimitiveTypes = new Set([
  "string",
  "number",
  "boolean",
  "unknown",
  "never",
  "any",
  "bigint",
  "symbol",
  "object",
])

const goTypes = new Set([
  "bool",
  "byte",
  "complex64",
  "complex128",
  "error",
  "float32",
  "float64",
  "int",
  "int8",
  "int16",
  "int32",
  "int64",
  "rune",
  "string",
  "uint",
  "uint8",
  "uint16",
  "uint32",
  "uint64",
  "uintptr",
])

const rustTypes = new Set([
  "bool",
  "char",
  "f32",
  "f64",
  "i8",
  "i16",
  "i32",
  "i64",
  "i128",
  "isize",
  "str",
  "u8",
  "u16",
  "u32",
  "u64",
  "u128",
  "usize",
])

const cFamilyTypes = new Set([
  "bool",
  "boolean",
  "byte",
  "char",
  "double",
  "float",
  "int",
  "long",
  "short",
  "signed",
  "size_t",
  "ssize_t",
  "string",
  "unsigned",
  "void",
])

const functionContext = new Set(["def", "fn", "func", "function"])
const typeContext = new Set([
  "as",
  "class",
  "enum",
  "extends",
  "implements",
  "impl",
  "infer",
  "instanceof",
  "interface",
  "keyof",
  "namespace",
  "new",
  "satisfies",
  "struct",
  "throws",
  "trait",
  "type",
])

type BlockComment = { open: string; close: string }

type LanguageRules = {
  kind: "text" | "code" | "markdown"
  keywords: ReadonlySet<string>
  types: ReadonlySet<string>
  lineComments: readonly string[]
  blockComments: readonly BlockComment[]
  hashCommentBoundary?: boolean
  strings: {
    single: boolean
    double: boolean
    backtick: "none" | "line" | "template" | "raw"
    pythonTriple: boolean
    pythonPrefix: boolean
    rustChar: boolean
  }
  preprocessorHeaders?: boolean
  cssHexColors?: boolean
}

const noStrings = {
  single: false,
  double: false,
  backtick: "none" as const,
  pythonTriple: false,
  pythonPrefix: false,
  rustChar: false,
}

const textRules: LanguageRules = {
  kind: "text",
  keywords: new Set<string>(),
  types: new Set<string>(),
  lineComments: [],
  blockComments: [],
  strings: noStrings,
}

const pythonRules: LanguageRules = {
  kind: "code",
  keywords: pythonKeywords,
  types: pythonTypes,
  lineComments: ["#"],
  blockComments: [],
  strings: {
    ...noStrings,
    single: true,
    double: true,
    pythonTriple: true,
    pythonPrefix: true,
  },
}

const jsRules: LanguageRules = {
  kind: "code",
  keywords: jsKeywords,
  types: jsPrimitiveTypes,
  lineComments: ["//"],
  blockComments: [{ open: "/*", close: "*/" }],
  strings: { ...noStrings, single: true, double: true, backtick: "template" },
}

const jsonRules: LanguageRules = {
  kind: "code",
  keywords: jsonKeywords,
  types: new Set<string>(),
  lineComments: [],
  blockComments: [],
  strings: { ...noStrings, single: true, double: true },
}

const bashRules: LanguageRules = {
  kind: "code",
  keywords: bashKeywords,
  types: new Set<string>(),
  lineComments: ["#"],
  blockComments: [],
  hashCommentBoundary: true,
  strings: { ...noStrings, single: true, double: true, backtick: "line" },
}

const goRules: LanguageRules = {
  kind: "code",
  keywords: goKeywords,
  types: goTypes,
  lineComments: ["//"],
  blockComments: [{ open: "/*", close: "*/" }],
  strings: { ...noStrings, single: true, double: true, backtick: "raw" },
}

const rustRules: LanguageRules = {
  kind: "code",
  keywords: rustKeywords,
  types: rustTypes,
  lineComments: ["//"],
  blockComments: [{ open: "/*", close: "*/" }],
  strings: { ...noStrings, single: true, double: true, rustChar: true },
}

const cFamilyRules: LanguageRules = {
  kind: "code",
  keywords: cFamilyKeywords,
  types: cFamilyTypes,
  lineComments: ["//"],
  blockComments: [{ open: "/*", close: "*/" }],
  strings: { ...noStrings, single: true, double: true },
  preprocessorHeaders: true,
}

const cssRules: LanguageRules = {
  kind: "code",
  keywords: cssKeywords,
  types: new Set<string>(),
  lineComments: [],
  blockComments: [{ open: "/*", close: "*/" }],
  strings: { ...noStrings, single: true, double: true },
  cssHexColors: true,
}

const markdownRules: LanguageRules = {
  kind: "markdown",
  keywords: new Set<string>(),
  types: new Set<string>(),
  lineComments: [],
  blockComments: [{ open: "<!--", close: "-->" }],
  strings: { ...noStrings, backtick: "line" },
}

const genericRules: LanguageRules = {
  kind: "code",
  keywords: new Set<string>(),
  types: new Set<string>(),
  lineComments: ["#", "//"],
  blockComments: [
    { open: "/*", close: "*/" },
    { open: "<!--", close: "-->" },
  ],
  strings: { ...noStrings, single: true, double: true, backtick: "line" },
}

function rulesFor(type: string): LanguageRules {
  switch (type) {
    case "python":
    case "py":
    case "python3":
      return pythonRules
    case "javascript":
    case "js":
    case "mjs":
    case "cjs":
    case "typescript":
    case "ts":
    case "jsx":
    case "tsx":
    case "javascriptreact":
    case "typescriptreact":
      return jsRules
    case "json":
      return jsonRules
    case "bash":
    case "sh":
    case "shell":
    case "zsh":
      return bashRules
    case "go":
    case "golang":
      return goRules
    case "rust":
    case "rs":
      return rustRules
    case "c":
    case "h":
    case "cpp":
    case "c++":
    case "cc":
    case "cxx":
    case "hpp":
    case "hh":
    case "java":
      return cFamilyRules
    case "css":
    case "scss":
    case "less":
      return cssRules
    case "markdown":
    case "md":
      return markdownRules
    case "text":
    case "txt":
      return textRules
    default:
      return genericRules
  }
}

const numberPattern =
  /^(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?|\.\d[\d_]*(?:[eE][+-]?\d[\d_]*)?)/
const identifierPattern = /^[A-Za-z_$][A-Za-z0-9_$]*/
const whitespacePattern = /^\s+/
const cPreprocessorInclude = /^(#[ \t]*)(include|import)([ \t]*)(<[^>\n]*>)/

const punctuationChars = new Set("{}()[],.;:=+-*/%<>!&|?@#~^\\")

type LexState = {
  kind: "comment" | "string"
  close: string
  escape: boolean
}

function findClose(line: string, from: number, close: string, escapes: boolean): number {
  let index = from
  while (index < line.length) {
    if (escapes && line[index] === "\\") {
      index += 2
      continue
    }
    if (line.startsWith(close, index)) return index
    index += 1
  }
  return -1
}

function isHashCommentBoundary(line: string, index: number): boolean {
  if (index === 0) return true
  const previous = line[index - 1] ?? ""
  return /[\s;|&()<>]/.test(previous)
}

function isUppercaseConstant(token: string): boolean {
  return token.length > 1 && /^[A-Z][A-Z0-9_]*$/.test(token)
}

function scanLine(
  line: string,
  rules: LanguageRules,
  incoming: LexState | undefined,
): { segments: SyntaxSegment[]; state: LexState | undefined } {
  const segments: SyntaxSegment[] = []
  let previous = ""
  const push = (text: string, kind: SyntaxKind) => {
    if (text.length === 0) return
    segments.push({ text, kind })
    if (text.trim().length > 0) previous = text
  }

  let state = incoming
  let index = 0
  if (state) {
    if (state.kind === "comment") {
      const closeIndex = line.indexOf(state.close)
      if (closeIndex < 0) {
        push(line, "comment")
        return { segments, state }
      }
      const end = closeIndex + state.close.length
      push(line.slice(0, end), "comment")
      index = end
      state = undefined
    } else {
      const closeIndex = findClose(line, 0, state.close, state.escape)
      if (closeIndex < 0) {
        push(line, "string")
        return { segments, state }
      }
      const end = closeIndex + state.close.length
      push(line.slice(0, end), "string")
      index = end
      state = undefined
    }
  }

  if (line.length === 0) return { segments, state }

  while (index < line.length) {
    const rest = line.slice(index)
    const character = String.fromCodePoint(line.codePointAt(index) ?? 0)

    const whitespace = whitespacePattern.exec(rest)
    if (whitespace) {
      push(whitespace[0], "text")
      index += whitespace[0].length
      continue
    }

    if (rules.kind === "markdown" && character === "#" && line.slice(0, index).trim() === "") {
      const heading = /^#{1,6}(?=[ \t]|$)/.exec(rest)
      if (heading) {
        push(heading[0], "keyword")
        index += heading[0].length
        continue
      }
    }

    if (rules.preprocessorHeaders && character === "#") {
      const directive = cPreprocessorInclude.exec(rest)
      if (directive) {
        const hash = directive[1] ?? "#"
        const word = directive[2] ?? ""
        const space = directive[3] ?? ""
        const header = directive[4] ?? ""
        push("#", "punctuation")
        push(hash.slice(1), "text")
        push(word, "keyword")
        push(space, "text")
        push(header, "string")
        index += directive[0].length
        continue
      }
    }

    let comment = false
    for (const block of rules.blockComments) {
      if (!line.startsWith(block.open, index)) continue
      const closeIndex = line.indexOf(block.close, index + block.open.length)
      comment = true
      if (closeIndex < 0) {
        push(rest, "comment")
        return {
          segments,
          state: { kind: "comment", close: block.close, escape: false },
        }
      }
      const end = closeIndex + block.close.length
      push(line.slice(index, end), "comment")
      index = end
      break
    }
    if (comment) continue

    for (const prefix of rules.lineComments) {
      if (!line.startsWith(prefix, index)) continue
      if (prefix === "#" && rules.hashCommentBoundary && !isHashCommentBoundary(line, index)) {
        continue
      }
      push(rest, "comment")
      return { segments, state: undefined }
    }

    if (rules.cssHexColors && character === "#") {
      const hex = /^#[0-9a-fA-F]{3,8}(?![0-9a-fA-F])/.exec(rest)
      if (hex) {
        push(hex[0], "number")
        index += hex[0].length
        continue
      }
    }

    if (rules.strings.pythonPrefix && /[rRbBuUfF]/.test(character)) {
      const prefixed = /^([rRbBuUfF]{1,2})("""|'''|"|')/.exec(rest)
      if (prefixed) {
        const prefix = prefixed[1] ?? ""
        const quote = prefixed[2] ?? character
        const quoteStart = index + prefix.length
        const contentStart = quoteStart + quote.length
        const triple = quote.length === 3
        const closeIndex = findClose(line, contentStart, quote, true)
        if (closeIndex >= 0) {
          const end = closeIndex + quote.length
          push(line.slice(index, end), "string")
          index = end
          continue
        }
        push(rest, "string")
        if (triple) {
          return {
            segments,
            state: { kind: "string", close: quote, escape: true },
          }
        }
        index = line.length
        continue
      }
    }

    if (character === '"' || character === "'" || character === "`") {
      const quoteStart = index
      let delimiter: string | null = null
      let escapes = true
      let multiline = false

      if (character === "'" && rules.strings.rustChar) {
        const literal = /^'(?:\\(?:u\{[0-9a-fA-F]+\}|x[0-9a-fA-F]{2}|.)|[^'\\\n])'/.exec(rest)
        if (literal) {
          push(literal[0], "string")
          index += literal[0].length
          continue
        }
        push(character, "punctuation")
        index += 1
        continue
      }

      if (character === '"' && rules.strings.double) {
        if (rules.strings.pythonTriple && line.startsWith('"""', index)) {
          delimiter = '"""'
          multiline = true
        } else {
          delimiter = '"'
        }
      } else if (character === "'" && rules.strings.single) {
        if (rules.strings.pythonTriple && line.startsWith("'''", index)) {
          delimiter = "'''"
          multiline = true
        } else {
          delimiter = "'"
        }
      } else if (character === "`" && rules.strings.backtick !== "none") {
        delimiter = "`"
        if (rules.strings.backtick === "template") {
          multiline = true
        } else if (rules.strings.backtick === "raw") {
          multiline = true
          escapes = false
        }
      }

      if (delimiter) {
        const contentStart = quoteStart + delimiter.length
        const closeIndex = findClose(line, contentStart, delimiter, escapes)
        if (closeIndex >= 0) {
          const end = closeIndex + delimiter.length
          push(line.slice(index, end), "string")
          index = end
          continue
        }
        push(line.slice(index), "string")
        if (multiline) {
          return {
            segments,
            state: { kind: "string", close: delimiter, escape: escapes },
          }
        }
        index = line.length
        continue
      }
    }

    if (/[0-9]/.test(character) || (character === "." && /[0-9]/.test(line[index + 1] ?? ""))) {
      const number = numberPattern.exec(rest)
      if (number) {
        push(number[0], "number")
        index += number[0].length
        continue
      }
    }

    const identifier = identifierPattern.exec(rest)
    if (identifier) {
      const token = identifier[0]
      let kind: SyntaxKind = "text"
      if (rules.keywords.has(token)) {
        kind = "keyword"
      } else if (functionContext.has(previous)) {
        kind = "function"
      } else if (rules.types.has(token)) {
        kind = "type"
      } else if (line[index + token.length] === "(") {
        kind = "function"
      } else if (typeContext.has(previous)) {
        kind = "type"
      } else if (isUppercaseConstant(token)) {
        kind = "text"
      } else if (/^[A-Z]/.test(token)) {
        kind = "type"
      }
      push(token, kind)
      index += token.length
      continue
    }

    if (punctuationChars.has(character)) {
      push(character, "punctuation")
      index += character.length
      continue
    }

    push(character, "text")
    index += character.length
  }

  return { segments, state }
}

/** Lightweight, deterministic highlighting for tool output and read_file previews. */
export function highlightLines(lines: readonly string[], filetype: string): SyntaxSegment[][] {
  const rules = rulesFor(normalizeLanguage(filetype))
  if (rules.kind === "text") {
    return lines.map((line) => [{ text: line, kind: "text" }])
  }
  let state: LexState | undefined
  const result: SyntaxSegment[][] = []
  for (const line of lines) {
    const scanned = scanLine(line, rules, state)
    result.push(scanned.segments)
    state = scanned.state
  }
  return result
}

export function highlightLine(line: string, filetype: string): SyntaxSegment[] {
  return highlightLines([line], filetype)[0] ?? []
}
