// Makes the bundled PDF.js (an ES module) available to viewer.js as window.pdfjsLib.
// First-party file; the library itself is pdf.min.mjs (PDF.js 4.10.38, Apache-2.0).
import * as pdfjsLib from "./pdf.min.mjs";
window.pdfjsLib = pdfjsLib;
