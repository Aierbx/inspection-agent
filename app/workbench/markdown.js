"use strict";

const markdownFactory = typeof module === "undefined" ? window.markdownit : require("./vendor/markdown-it.min.js");
const workbenchMarkdown = markdownFactory({html: false, linkify: false});

// Render image labels without fetching URLs from model output.
workbenchMarkdown.renderer.rules.image = (tokens, index, options, env, renderer) =>
    workbenchMarkdown.utils.escapeHtml(renderer.renderInlineAsText(tokens[index].children, options, env));
workbenchMarkdown.renderer.rules.table_open = () => '<div class="table-scroll"><table>\n';
workbenchMarkdown.renderer.rules.table_close = () => '</table></div>\n';

function renderMarkdown(text) {
    return workbenchMarkdown.render(text);
}

function showMarkdown(element, text) {
    element.classList.add("markdown-body");
    element.innerHTML = renderMarkdown(text);
    return element;
}

if (typeof module !== "undefined") module.exports = {renderMarkdown};
