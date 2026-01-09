#!/usr/bin/env python3
"""
Tang Code (唐律疏議) Translation Script

Translates the Tang Dynasty legal code from Traditional Chinese to English
using a local Ollama model (deepseek-r1:32b).

Features:
- Article-by-article translation for quality
- Checkpointing/resume capability with graceful shutdown
- Error handling with skip & flag
- Structured Markdown and JSON output
- Pinyin generation for Chinese titles
- Incremental saving (each article saved immediately)
- Signal handling for clean interruption (Ctrl+C)

Usage:
    python translate.py                    # Translate all (resume if interrupted)
    python translate.py --no-resume        # Start fresh, ignore checkpoint
    python translate.py --chapter 1        # Translate only chapter 1
    python translate.py --status           # Check progress without running
    python translate.py --generate-json    # Generate JSON from existing translations
"""

import argparse
import json
import logging
import os
import re
import signal
import sys
import time
import zipfile
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Tuple, Dict, Any
from html.parser import HTMLParser
import requests

# ============================================================================
# Configuration
# ============================================================================

CONFIG = {
    "ollama_url": "http://localhost:11434",
    "model": "deepseek-r1:32b",
    "timeout": 1800,  # 30 minutes
    "max_retries": 3,
    "epub_path": "tang_code_trad_chinese.epub",
    "extract_dir": ".epub_extracted",
    "output_dir": "translated",
    "progress_file": "progress.json",
    "log_file": "translation.log",
}

# Chapter category mappings (Traditional Chinese to English)
CHAPTER_CATEGORIES = {
    "名例": "General Principles",
    "衛禁": "Guards and Prohibitions",
    "職制": "Official System",
    "戶婚": "Household and Marriage",
    "廐庫": "Stables and Treasuries",
    "擅興": "Unauthorized Raising of Troops",
    "賊盜": "Robbery and Theft",
    "鬥訟": "Assault and Accusations",
    "詐僞": "Fraud and Counterfeiting",
    "雜律": "Miscellaneous Statutes",
    "捕亡": "Arrest and Flight",
    "斷獄": "Judgment and Prison",
}

# ============================================================================
# Data Classes
# ============================================================================


@dataclass
class Annotation:
    chinese: str
    english: str = ""
    translation_status: str = "pending"
    error: str = ""


@dataclass
class QAPair:
    question_chinese: str
    answer_chinese: str
    question_english: str = ""
    answer_english: str = ""
    translation_status: str = "pending"
    error: str = ""


@dataclass
class Article:
    article_id: str
    article_number: int
    global_article_number: int
    title_chinese: str
    title_pinyin: str = ""
    title_english: str = ""
    law_text_chinese: str = ""
    law_text_english: str = ""
    commentary_chinese: str = ""
    commentary_english: str = ""
    annotations: List = field(default_factory=list)
    qa_pairs: List = field(default_factory=list)
    footnotes_chinese: str = ""
    footnotes_english: str = ""
    translation_status: str = "pending"
    translation_errors: List = field(default_factory=list)
    raw_html: str = ""


@dataclass
class Chapter:
    chapter_number: int
    chapter_id: str
    file_name: str
    title_chinese: str
    title_english: str = ""
    category_chinese: str = ""
    category_english: str = ""
    subtitle_chinese: str = ""
    article_count: int = 0
    articles: List = field(default_factory=list)
    translation_status: str = "pending"


# ============================================================================
# HTML Parser for XHTML content
# ============================================================================


class TextExtractor(HTMLParser):
    """Simple HTML parser to extract text content."""

    def __init__(self):
        super().__init__()
        self.text_parts = []
        self.in_style = False
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        if tag == "style":
            self.in_style = True
        elif tag == "script":
            self.in_script = True
        elif tag == "br":
            self.text_parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
        elif tag == "script":
            self.in_script = False
        elif tag in ("p", "div", "dd", "dt", "li", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.text_parts.append("\n")

    def handle_data(self, data):
        if not self.in_style and not self.in_script:
            # Filter out invisible placeholder characters
            cleaned = data.replace("\u3008", "").replace("\u3009", "")  # 〈〉
            if cleaned.strip():
                self.text_parts.append(cleaned)

    def get_text(self):
        text = "".join(self.text_parts)
        # Clean up multiple newlines
        text = re.sub(r"\n\s*\n", "\n\n", text)
        return text.strip()


def slugify(text: str, max_length: int = 40) -> str:
    """Convert text to URL-safe slug for filenames."""
    if not text:
        return "untitled"
    # Remove non-alphanumeric characters, convert spaces to underscores
    slug = re.sub(r"[^\w\s-]", "", text.lower())
    slug = re.sub(r"[\s_-]+", "_", slug).strip("_")
    return slug[:max_length] if slug else "untitled"


def html_to_text(html_content: str) -> str:
    """Convert HTML to plain text."""
    parser = TextExtractor()
    parser.feed(html_content)
    return parser.get_text()


def extract_text_preserve_structure(html_content: str) -> str:
    """Extract text while preserving some structure markers."""
    # Remove style tags and their content
    html_content = re.sub(r"<style[^>]*>.*?</style>", "", html_content, flags=re.DOTALL)

    # Replace br tags with newlines
    html_content = re.sub(r"<br\s*/?>", "\n", html_content)

    # Add newlines after block elements
    html_content = re.sub(r"</(?:p|div|dd|dl|dt)>", "\n", html_content)

    # Remove all remaining HTML tags
    text = re.sub(r"<[^>]+>", "", html_content)

    # Clean up whitespace
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n", "\n\n", text)

    # Remove invisible characters used as brackets
    text = text.replace("\u3008", "").replace("\u3009", "")

    return text.strip()


# ============================================================================
# Ollama Client
# ============================================================================


class OllamaClient:
    """Client for interacting with local Ollama API."""

    def __init__(self, base_url: str, model: str, timeout: int):
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        self.logger = logging.getLogger("ollama")

    def health_check(self) -> bool:
        """Check if Ollama is running and model is available."""
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=10)
            if response.status_code == 200:
                models = response.json().get("models", [])
                model_names = [m["name"] for m in models]
                if self.model in model_names:
                    return True
                # Check without tag
                base_model = self.model.split(":")[0]
                for name in model_names:
                    if name.startswith(base_model):
                        return True
            return False
        except Exception as e:
            self.logger.error(f"Health check failed: {e}")
            return False

    def translate(
        self, text: str, context: dict, max_retries: int = 3
    ) -> Tuple[str, bool, str]:
        """
        Translate text using Ollama.

        Returns: (translation, success, error_message)
        """
        if not text or not text.strip():
            return "", True, ""

        prompt = self._build_prompt(text, context)
        error = "Unknown error"

        for attempt in range(max_retries):
            try:
                self.logger.debug(f"Translation attempt {attempt + 1}/{max_retries}")

                response = requests.post(
                    f"{self.base_url}/api/generate",
                    json={
                        "model": self.model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {
                            "temperature": 0.3,
                            "num_predict": 4096,
                        },
                    },
                    timeout=self.timeout,
                )

                if response.status_code == 200:
                    result = response.json()
                    translation = result.get("response", "").strip()

                    # Clean up the response - remove thinking tags if present
                    translation = self._clean_response(translation)

                    if translation:
                        return translation, True, ""
                    else:
                        error = "Empty response from model"
                        self.logger.warning(f"Attempt {attempt + 1}: {error}")
                else:
                    error = f"HTTP {response.status_code}: {response.text[:200]}"
                    self.logger.warning(f"Attempt {attempt + 1}: {error}")

            except requests.exceptions.Timeout:
                error = f"Timeout after {self.timeout}s"
                self.logger.warning(f"Attempt {attempt + 1}: {error}")
            except Exception as e:
                error = str(e)
                self.logger.warning(f"Attempt {attempt + 1}: {error}")

            if attempt < max_retries - 1:
                time.sleep(2)  # Brief pause before retry

        return "", False, f"Failed after {max_retries} attempts: {error}"

    def get_pinyin_and_translation(
        self, chinese_title: str
    ) -> Tuple[str, str, bool, str]:
        """
        Get pinyin and English translation for a Chinese title.

        Returns: (pinyin, english, success, error_message)
        """
        prompt = f"""For the following Classical Chinese legal term, provide:
1. The pinyin (with tone marks)
2. An English translation

Term: {chinese_title}

Respond in exactly this format (no other text):
PINYIN: [pinyin with tones]
ENGLISH: [English translation]"""

        error = "Unknown error"
        for attempt in range(CONFIG["max_retries"]):
            try:
                response = requests.post(
                    f"{self.base_url}/api/generate",
                    json={
                        "model": self.model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0.1, "num_predict": 256},
                    },
                    timeout=120,
                )

                if response.status_code == 200:
                    result = response.json().get("response", "").strip()
                    result = self._clean_response(result)

                    # Parse response
                    pinyin = ""
                    english = ""

                    for line in result.split("\n"):
                        line = line.strip()
                        if line.upper().startswith("PINYIN:"):
                            pinyin = line[7:].strip()
                        elif line.upper().startswith("ENGLISH:"):
                            english = line[8:].strip()

                    if pinyin and english:
                        return pinyin, english, True, ""
                else:
                    error = f"HTTP {response.status_code}"

            except Exception as e:
                error = str(e)
                self.logger.warning(f"Pinyin attempt {attempt + 1} failed: {e}")

            if attempt < CONFIG["max_retries"] - 1:
                time.sleep(1)

        return "", chinese_title, False, f"Failed to get pinyin/translation: {error}"

    def _build_prompt(self, text: str, context: dict) -> str:
        """Build translation prompt with context."""
        section_type = context.get("section_type", "text")
        chapter_num = context.get("chapter_num", "")
        chapter_title = context.get("chapter_title", "")
        article_num = context.get("article_num", "")
        article_title = context.get("article_title", "")

        section_guidance = {
            "law_text": "This is the actual legal statute text. Translate precisely while maintaining readability.",
            "commentary": "This is official commentary (疏議) explaining the law. Preserve the explanatory tone.",
            "annotation": "This is a brief annotation. Translate concisely.",
            "question": "This is a question (問曰) in a Q&A dialogue. Maintain the interrogative form.",
            "answer": "This is an answer (答曰) in a Q&A dialogue. Maintain the explanatory response form.",
            "footnote": "These are editorial/scholarly footnotes. Translate the scholarly annotations.",
        }

        guidance = section_guidance.get(section_type, "Translate accurately.")

        return f"""You are an expert translator specializing in Classical Chinese legal texts.

CONTEXT:
- Document: Tang Code (唐律疏議), the comprehensive legal code of the Tang Dynasty, compiled in 653 CE
- Chapter: {chapter_num} - {chapter_title}
- Article: {article_num} - {article_title}
- Section type: {section_type}

TASK:
Translate the following Classical Chinese legal text into clear, modern English.

GUIDELINES:
1. Prioritize clarity and readability - this should be understandable to modern readers
2. Preserve legal terminology accuracy; include original Chinese term in parentheses for key legal concepts
3. Keep traditional Chinese units in original form with romanization (e.g., 斤 = jīn, 里 = lǐ)
4. For punishments, clearly convey the severity
5. For historical/classical references, briefly clarify if essential for understanding
6. {guidance}

TEXT TO TRANSLATE:
{text}

Provide ONLY the English translation. No explanations, notes, or meta-commentary."""

    def _clean_response(self, text: str) -> str:
        """Clean up model response, removing thinking tags etc."""
        # Remove <think>...</think> blocks (deepseek-r1 thinking)
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
        # Remove any other XML-like tags
        text = re.sub(r"<[^>]+>", "", text)
        # Clean up whitespace
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


# ============================================================================
# EPUB Parser
# ============================================================================


class EPUBParser:
    """Parser for Tang Code EPUB files."""

    def __init__(self, epub_path: str, extract_dir: str):
        self.epub_path = Path(epub_path)
        self.extract_dir = Path(extract_dir)
        self.logger = logging.getLogger("parser")

    def extract_epub(self) -> bool:
        """Extract EPUB contents if not already extracted."""
        if self.extract_dir.exists():
            self.logger.info(f"Using existing extraction at {self.extract_dir}")
            return True

        try:
            with zipfile.ZipFile(self.epub_path, "r") as zf:
                zf.extractall(self.extract_dir)
            self.logger.info(f"Extracted EPUB to {self.extract_dir}")
            return True
        except Exception as e:
            self.logger.error(f"Failed to extract EPUB: {e}")
            return False

    def get_chapter_files(self) -> List[Path]:
        """Get list of chapter XHTML files in order."""
        ops_dir = self.extract_dir / "OPS"
        files = list(ops_dir.glob("c*.xhtml"))

        # Sort by chapter number
        def sort_key(f):
            name = f.stem
            # Extract number from filename like c1_..., c10_..., c0_...
            match = re.match(r"c(\d+)", name)
            return int(match.group(1)) if match else 999

        return sorted(files, key=sort_key)

    def parse_chapter(
        self, file_path: Path, chapter_number: int, global_article_offset: int
    ) -> Chapter:
        """Parse a chapter XHTML file into structured data."""
        self.logger.info(f"Parsing {file_path.name}")

        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Extract chapter title from <title> tag
        title_match = re.search(r"<title>([^<]+)</title>", content)
        title_chinese = title_match.group(1) if title_match else f"卷第{chapter_number}"

        # Extract category and subtitle from header
        category_chinese = ""
        subtitle_chinese = ""
        header_match = re.search(
            r"故唐律疏議卷第[一二三四五六七八九十百]+[^<]*?([名衛職戶廐擅賊鬥詐雜捕斷][例禁制婚庫興盜訟僞律亡獄][一二三四五六七八九十]*)[　\s]*([^<]*凡[一二三四五六七八九十百]+條)?",
            content,
        )
        if header_match:
            category_chinese = (
                header_match.group(1).strip() if header_match.group(1) else ""
            )
            subtitle_chinese = (
                header_match.group(2).strip() if header_match.group(2) else ""
            )

        # Get category English translation
        category_base = re.sub(r"[一二三四五六七八九十]+$", "", category_chinese)
        category_english = CHAPTER_CATEGORIES.get(category_base, "")

        chapter = Chapter(
            chapter_number=chapter_number,
            chapter_id=f"c{chapter_number}",
            file_name=file_path.name,
            title_chinese=title_chinese,
            category_chinese=category_chinese,
            category_english=category_english,
            subtitle_chinese=subtitle_chinese,
        )

        # Split into sections
        sections = re.split(r"</section>\s*<section[^>]*>", content)

        article_num_in_chapter = 0
        for section in sections:
            # Look for h2 headers which mark articles
            h2_match = re.search(
                r"<h2[^>]*>([^<]*(?:<[^>]+>[^<]*)*)</h2>", section, re.DOTALL
            )
            if not h2_match:
                continue

            # Extract article title (may have nested spans)
            h2_content = h2_match.group(1)
            title_text = html_to_text(h2_content)

            # Parse article number and title
            # Format: "1 笞刑" or "8 八議者" or "校勘記"
            art_match = re.match(r"(\d+)\s+(.+)", title_text)
            if art_match:
                article_num = int(art_match.group(1))
                article_title = art_match.group(2).strip()
            else:
                # Non-numbered section (like 校勘記)
                article_num_in_chapter += 1
                article_num = 0
                article_title = title_text.strip()

            article_num_in_chapter += 1
            global_article_num = global_article_offset + article_num_in_chapter

            article = Article(
                article_id=f"c{chapter_number}_a{article_num_in_chapter}",
                article_number=article_num if article_num else article_num_in_chapter,
                global_article_number=global_article_num,
                title_chinese=article_title,
                raw_html=section,
            )

            # Extract content components
            self._extract_article_content(article, section)

            chapter.articles.append(article)

        chapter.article_count = len(chapter.articles)
        return chapter

    def _extract_article_content(self, article: Article, section_html: str):
        """Extract law text, commentary, annotations, and Q&A from article HTML."""

        # Extract law text (navy colored spans)
        law_parts = re.findall(
            r"<span[^>]*color:\s*navy[^>]*>([^<]+(?:<[^>]+>[^<]*)*)</span>",
            section_html,
        )
        if law_parts:
            law_text = " ".join(html_to_text(p) for p in law_parts)
            article.law_text_chinese = law_text.strip()

        # Extract annotations (small tags with specific styling, content in 〈〉)
        # These appear as: 〈贖銅一斤。〉
        annotations = []
        annot_pattern = r"<small[^>]*>(?:<[^>]*>)*〈([^〉]+)〉"
        for match in re.finditer(annot_pattern, section_html):
            annot_text = html_to_text(match.group(1))
            if annot_text.strip():
                annotations.append(Annotation(chinese=annot_text.strip()))

        # Also check for explicit 注： sections
        note_matches = re.findall(r"<p>注：([^<]+(?:<[^>]+>[^<]*)*)</p>", section_html)
        for note in note_matches:
            note_text = html_to_text(note)
            if note_text.strip():
                annotations.append(Annotation(chinese=f"注：{note_text.strip()}"))

        article.annotations = annotations

        # Extract commentary (【疏】議曰 sections)
        commentary_parts = []
        # Find all 【疏】議曰 blocks
        shu_pattern = r"【疏】議曰[：:]((?:(?!【疏】議曰).)*)(?=【疏】議曰|$|<h2|問曰)"
        for match in re.finditer(shu_pattern, section_html, re.DOTALL):
            text = html_to_text(match.group(1))
            if text.strip():
                commentary_parts.append(text.strip())

        # Also capture standalone commentary in <dd> or <p> tags containing 【疏】
        if not commentary_parts:
            dd_pattern = r"<dd>【疏】議曰[：:]([^<]+(?:<[^>]+>[^<]*)*)</dd>"
            for match in re.finditer(dd_pattern, section_html):
                text = html_to_text(match.group(1))
                if text.strip():
                    commentary_parts.append(text.strip())

        article.commentary_chinese = "\n\n".join(commentary_parts)

        # Extract Q&A pairs (問曰/答曰)
        qa_pairs = []
        full_text = extract_text_preserve_structure(section_html)

        # Find question-answer pairs
        qa_pattern = r"問曰[：:]([^答]+)答曰[：:]([^問]+?)(?=問曰|$)"
        for match in re.finditer(qa_pattern, full_text):
            question = match.group(1).strip()
            answer = match.group(2).strip()
            if question and answer:
                qa_pairs.append(
                    QAPair(question_chinese=question, answer_chinese=answer)
                )

        article.qa_pairs = qa_pairs

        # Check if this is a footnotes section (校勘記)
        if "校勘記" in article.title_chinese or "校勘" in article.title_chinese:
            # Extract all footnote content
            footnote_text = extract_text_preserve_structure(section_html)
            # Remove the title
            footnote_text = re.sub(r"^.*校勘記\s*", "", footnote_text)
            article.footnotes_chinese = footnote_text.strip()


# ============================================================================
# Progress Tracker
# ============================================================================


class ProgressTracker:
    """Tracks translation progress for resume capability."""

    def __init__(self, progress_file: str):
        self.progress_file = Path(progress_file)
        self.progress = self._load()
        self.logger = logging.getLogger("progress")

    def _load(self) -> dict:
        """Load progress from file."""
        if self.progress_file.exists():
            try:
                with open(self.progress_file, "r") as f:
                    return json.load(f)
            except Exception as e:
                logging.warning(f"Failed to load progress file: {e}")
        return {
            "started_at": datetime.now().isoformat(),
            "last_updated": None,
            "completed_articles": [],
            "failed_articles": [],
            "chapters_completed": [],
            "current_chapter": None,
            "current_article": None,
        }

    def save(self):
        """Save progress to file."""
        self.progress["last_updated"] = datetime.now().isoformat()
        with open(self.progress_file, "w") as f:
            json.dump(self.progress, f, indent=2, ensure_ascii=False)

    def is_article_complete(self, article_id: str) -> bool:
        """Check if article has been translated."""
        return article_id in self.progress["completed_articles"]

    def mark_article_complete(self, article_id: str):
        """Mark article as successfully translated."""
        if article_id not in self.progress["completed_articles"]:
            self.progress["completed_articles"].append(article_id)
        self.save()

    def mark_article_failed(self, article_id: str, error: str):
        """Mark article as failed."""
        failure = {
            "article_id": article_id,
            "error": error,
            "timestamp": datetime.now().isoformat(),
        }
        self.progress["failed_articles"].append(failure)
        self.save()

    def mark_chapter_complete(self, chapter_id: str):
        """Mark chapter as complete."""
        if chapter_id not in self.progress["chapters_completed"]:
            self.progress["chapters_completed"].append(chapter_id)
        self.save()

    def set_current(self, chapter_id: str, article_id: Optional[str] = None):
        """Set current chapter/article being processed."""
        self.progress["current_chapter"] = chapter_id
        self.progress["current_article"] = article_id
        self.save()

    def get_stats(self) -> dict:
        """Get progress statistics."""
        return {
            "completed": len(self.progress["completed_articles"]),
            "failed": len(self.progress["failed_articles"]),
            "chapters_done": len(self.progress["chapters_completed"]),
        }

    def get_detailed_stats(self) -> dict:
        """Get detailed progress statistics."""
        return {
            "completed": len(self.progress["completed_articles"]),
            "failed": len(self.progress["failed_articles"]),
            "chapters_done": len(self.progress["chapters_completed"]),
            "chapters_completed": self.progress.get("chapters_completed", []),
            "started_at": self.progress.get("started_at"),
            "last_updated": self.progress.get("last_updated"),
            "current_chapter": self.progress.get("current_chapter"),
            "current_article": self.progress.get("current_article"),
            "failed_articles": self.progress.get("failed_articles", []),
        }

    def estimate_remaining(
        self, total_articles: int = 513, avg_minutes: float = 3.5
    ) -> dict:
        """Estimate remaining time based on progress."""
        completed = len(self.progress["completed_articles"])
        remaining = max(0, total_articles - completed)
        est_minutes = remaining * avg_minutes
        return {
            "completed": completed,
            "remaining": remaining,
            "total": total_articles,
            "percent": (completed / total_articles) * 100 if total_articles > 0 else 0,
            "est_minutes": est_minutes,
            "est_hours": est_minutes / 60,
        }


# ============================================================================
# Output Generators
# ============================================================================


class MarkdownGenerator:
    """Generates markdown output for translated chapters with incremental saving."""

    def __init__(self, output_dir: str):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)

    def get_chapter_dir(self, chapter: Chapter) -> Path:
        """Get/create chapter directory."""
        chapter_dir = self.output_dir / f"chapter_{chapter.chapter_number:02d}"
        chapter_dir.mkdir(parents=True, exist_ok=True)
        return chapter_dir

    def save_chapter_meta(self, chapter: Chapter) -> Path:
        """Save chapter metadata JSON."""
        chapter_dir = self.get_chapter_dir(chapter)
        filepath = chapter_dir / "_meta.json"

        meta = {
            "chapter_number": chapter.chapter_number,
            "chapter_id": chapter.chapter_id,
            "file_name": chapter.file_name,
            "title_chinese": chapter.title_chinese,
            "title_english": chapter.title_english,
            "category_chinese": chapter.category_chinese,
            "category_english": chapter.category_english,
            "subtitle_chinese": chapter.subtitle_chinese,
            "article_count": chapter.article_count,
            "translation_status": chapter.translation_status,
            "updated_at": datetime.now().isoformat(),
        }

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)

        return filepath

    def save_article(self, chapter: Chapter, article: Article) -> Path:
        """Save single article immediately after translation."""
        chapter_dir = self.get_chapter_dir(chapter)

        # Generate filename with English slug
        slug = slugify(article.title_english or article.title_chinese)
        base_filename = f"article_{article.article_number:03d}_{slug}"
        md_filepath = chapter_dir / f"{base_filename}.md"
        json_filepath = chapter_dir / f"{base_filename}.json"

        # Generate article markdown
        lines = self._generate_standalone_article_md(chapter, article)
        content = "\n".join(lines)

        with open(md_filepath, "w", encoding="utf-8") as f:
            f.write(content)

        # Save article metadata as JSON for reliable resume
        article_meta = {
            "article_id": article.article_id,
            "article_number": article.article_number,
            "global_article_number": article.global_article_number,
            "title_chinese": article.title_chinese,
            "title_pinyin": article.title_pinyin,
            "title_english": article.title_english,
            "law_text": {
                "chinese": article.law_text_chinese,
                "english": article.law_text_english,
            },
            "commentary": {
                "chinese": article.commentary_chinese,
                "english": article.commentary_english,
            },
            "annotations": [
                {"chinese": a.chinese, "english": a.english}
                for a in article.annotations
            ],
            "qa_pairs": [
                {
                    "question_chinese": qa.question_chinese,
                    "question_english": qa.question_english,
                    "answer_chinese": qa.answer_chinese,
                    "answer_english": qa.answer_english,
                }
                for qa in article.qa_pairs
            ],
            "footnotes": {
                "chinese": article.footnotes_chinese,
                "english": article.footnotes_english,
            }
            if article.footnotes_chinese
            else None,
            "translation_status": article.translation_status,
            "translation_errors": article.translation_errors,
            "saved_at": datetime.now().isoformat(),
        }

        with open(json_filepath, "w", encoding="utf-8") as f:
            json.dump(article_meta, f, indent=2, ensure_ascii=False)

        return md_filepath

    def load_article_from_json(self, json_path: Path) -> Optional[Article]:
        """Load article data from JSON file."""
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            article = Article(
                article_id=data["article_id"],
                article_number=data["article_number"],
                global_article_number=data.get("global_article_number", 0),
                title_chinese=data["title_chinese"],
                title_pinyin=data.get("title_pinyin", ""),
                title_english=data.get("title_english", ""),
                law_text_chinese=data.get("law_text", {}).get("chinese", ""),
                law_text_english=data.get("law_text", {}).get("english", ""),
                commentary_chinese=data.get("commentary", {}).get("chinese", ""),
                commentary_english=data.get("commentary", {}).get("english", ""),
                footnotes_chinese=data.get("footnotes", {}).get("chinese", "")
                if data.get("footnotes")
                else "",
                footnotes_english=data.get("footnotes", {}).get("english", "")
                if data.get("footnotes")
                else "",
                translation_status=data.get("translation_status", "unknown"),
                translation_errors=data.get("translation_errors", []),
            )

            # Load annotations
            for annot_data in data.get("annotations", []):
                article.annotations.append(
                    Annotation(
                        chinese=annot_data.get("chinese", ""),
                        english=annot_data.get("english", ""),
                    )
                )

            # Load Q&A pairs
            for qa_data in data.get("qa_pairs", []):
                article.qa_pairs.append(
                    QAPair(
                        question_chinese=qa_data.get("question_chinese", ""),
                        question_english=qa_data.get("question_english", ""),
                        answer_chinese=qa_data.get("answer_chinese", ""),
                        answer_english=qa_data.get("answer_english", ""),
                    )
                )

            return article
        except Exception as e:
            logging.warning(f"Failed to load article from {json_path}: {e}")
            return None

    def load_chapter_from_disk(self, chapter_num: int) -> Optional[Chapter]:
        """Load chapter and its articles from disk."""
        chapter_dir = self.output_dir / f"chapter_{chapter_num:02d}"
        meta_file = chapter_dir / "_meta.json"

        if not meta_file.exists():
            return None

        try:
            with open(meta_file, "r", encoding="utf-8") as f:
                meta = json.load(f)

            chapter = Chapter(
                chapter_number=meta["chapter_number"],
                chapter_id=meta["chapter_id"],
                file_name=meta.get("file_name", ""),
                title_chinese=meta["title_chinese"],
                title_english=meta.get("title_english", ""),
                category_chinese=meta.get("category_chinese", ""),
                category_english=meta.get("category_english", ""),
                subtitle_chinese=meta.get("subtitle_chinese", ""),
                article_count=meta.get("article_count", 0),
                translation_status=meta.get("translation_status", "unknown"),
            )

            # Load all article JSON files
            article_jsons = sorted(chapter_dir.glob("article_*.json"))
            for json_path in article_jsons:
                article = self.load_article_from_json(json_path)
                if article:
                    chapter.articles.append(article)

            return chapter
        except Exception as e:
            logging.warning(f"Failed to load chapter {chapter_num} from disk: {e}")
            return None

    def _generate_standalone_article_md(
        self, chapter: Chapter, article: Article
    ) -> List[str]:
        """Generate markdown for a standalone article file."""
        lines = []

        # Article header with pinyin (use # since it's standalone)
        if article.title_english and article.title_pinyin:
            lines.append(
                f"# Article {article.article_number}: {article.title_english} ({article.title_chinese}, {article.title_pinyin})"
            )
        elif article.title_english:
            lines.append(
                f"# Article {article.article_number}: {article.title_english} ({article.title_chinese})"
            )
        else:
            lines.append(f"# Article {article.article_number}: {article.title_chinese}")

        lines.append("")

        # Chapter context breadcrumb
        chapter_title = chapter.title_english or f"Chapter {chapter.chapter_number}"
        if chapter.category_english:
            lines.append(
                f"> **{chapter_title}** ({chapter.title_chinese}) - {chapter.category_english}"
            )
        else:
            lines.append(f"> **{chapter_title}** ({chapter.title_chinese})")
        lines.append(f"> Article ID: `{article.article_id}`")

        # Translation status warning if incomplete
        if article.translation_status == "failed":
            lines.append(">")
            lines.append(
                f"> **Warning:** Translation incomplete. Errors: {', '.join(article.translation_errors)}"
            )
        elif article.translation_status == "partial":
            lines.append(">")
            lines.append(
                f"> **Note:** Partial translation. Some sections may have errors."
            )

        lines.append("")
        lines.append("---")
        lines.append("")

        # Law Text
        if article.law_text_chinese:
            lines.append("## Law Text (律文)")
            lines.append("")
            lines.append("**Original (原文):**")
            lines.append(f"> {article.law_text_chinese}")
            lines.append("")
            if article.law_text_english:
                lines.append("**Translation:**")
                lines.append("")
                lines.append(article.law_text_english)
            else:
                lines.append("*[Translation pending]*")
            lines.append("")

        # Annotations
        if article.annotations:
            lines.append("## Annotations (注)")
            lines.append("")
            for i, annot in enumerate(article.annotations, 1):
                lines.append(f"**{i}. Original:** {annot.chinese}")
                if annot.english:
                    lines.append(f"")
                    lines.append(f"**Translation:** {annot.english}")
                lines.append("")

        # Commentary
        if article.commentary_chinese:
            lines.append("## Commentary (疏議)")
            lines.append("")
            lines.append("**Original:**")
            for para in article.commentary_chinese.split("\n\n"):
                if para.strip():
                    lines.append(f"> {para.strip()}")
                    lines.append(">")
            lines.append("")
            if article.commentary_english:
                lines.append("**Translation:**")
                lines.append("")
                lines.append(article.commentary_english)
            else:
                lines.append("*[Translation pending]*")
            lines.append("")

        # Q&A Pairs
        if article.qa_pairs:
            lines.append("## Questions and Answers (問答)")
            lines.append("")
            for i, qa in enumerate(article.qa_pairs, 1):
                lines.append(f"**Q{i} (問):** {qa.question_chinese}")
                if qa.question_english:
                    lines.append("")
                    lines.append(f"*{qa.question_english}*")
                lines.append("")
                lines.append(f"**A{i} (答):** {qa.answer_chinese}")
                if qa.answer_english:
                    lines.append("")
                    lines.append(f"*{qa.answer_english}*")
                lines.append("")

        # Footnotes
        if article.footnotes_chinese:
            lines.append("## Editorial Notes (校勘記)")
            lines.append("")
            lines.append("**Original:**")
            lines.append(f"> {article.footnotes_chinese}")
            lines.append("")
            if article.footnotes_english:
                lines.append("**Translation:**")
                lines.append("")
                lines.append(article.footnotes_english)
            lines.append("")

        return lines

    def generate_index(self, chapters: List[Chapter]) -> str:
        """Generate index/table of contents with links to individual articles."""
        lines = [
            "# Tang Code (唐律疏議) - Translation Index",
            "",
            "**Tang Dynasty Legal Code with Commentary**",
            "",
            f"Translated using: {CONFIG['model']}",
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            "",
            "---",
            "",
            "## Table of Contents",
            "",
        ]

        total_articles = 0
        for chapter in chapters:
            chapter_title = chapter.title_english or chapter.title_chinese
            cat = f" - {chapter.category_english}" if chapter.category_english else ""
            chapter_dir = f"chapter_{chapter.chapter_number:02d}"
            status_icon = "✓" if chapter.translation_status == "complete" else "◐"

            lines.append(f"### {chapter_title}{cat} [{status_icon}]")
            lines.append(f"> {chapter.title_chinese}")
            lines.append("")

            # List all articles in this chapter
            for article in chapter.articles:
                slug = slugify(article.title_english or article.title_chinese)
                filename = f"article_{article.article_number:03d}_{slug}.md"
                article_path = f"{chapter_dir}/{filename}"

                article_title = article.title_english or article.title_chinese
                if article.title_pinyin:
                    display = f"{article.article_number}. [{article_title}]({article_path}) ({article.title_chinese}, {article.title_pinyin})"
                else:
                    display = f"{article.article_number}. [{article_title}]({article_path}) ({article.title_chinese})"

                # Add status indicator
                if article.translation_status == "complete":
                    display += " ✓"
                elif article.translation_status == "failed":
                    display += " ✗"
                else:
                    display += " ◐"

                lines.append(f"- {display}")
                total_articles += 1

            lines.append("")

        lines.extend(
            [
                "---",
                "",
                "## Statistics",
                "",
                f"- **Total Chapters:** {len(chapters)}",
                f"- **Total Articles:** {total_articles}",
                "",
                "## Legend",
                "",
                "- ✓ = Complete",
                "- ◐ = Partial",
                "- ✗ = Failed",
            ]
        )

        return "\n".join(lines)

    def save_index(self, chapters: List[Chapter]) -> Path:
        """Save index file."""
        content = self.generate_index(chapters)
        filepath = self.output_dir / "index.md"
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)
        return filepath

    def update_chapter_meta_status(self, chapter: Chapter) -> Path:
        """Update chapter meta with final status."""
        return self.save_chapter_meta(chapter)


class JSONGenerator:
    """Generates JSON output for the translated Tang Code."""

    def __init__(self, output_dir: str):
        self.output_dir = Path(output_dir)

    def generate_json(self, chapters: List[Chapter], failed_articles: List) -> dict:
        """Generate complete JSON structure."""
        total_articles = sum(c.article_count for c in chapters)

        data = {
            "title": "Tang Code (唐律疏議)",
            "title_chinese": "唐律疏議",
            "description": "Tang Dynasty Legal Code with Commentary - English Translation",
            "source": "Traditional Chinese EPUB from Wikisource",
            "translated_with": CONFIG["model"],
            "translated_at": datetime.now().isoformat(),
            "total_chapters": len(chapters),
            "total_articles": total_articles,
            "chapters": [],
            "failed_translations": failed_articles,
        }

        for chapter in chapters:
            chapter_data = {
                "chapter_number": chapter.chapter_number,
                "chapter_id": chapter.chapter_id,
                "title_chinese": chapter.title_chinese,
                "title_english": chapter.title_english,
                "category_chinese": chapter.category_chinese,
                "category_english": chapter.category_english,
                "article_count": chapter.article_count,
                "translation_status": chapter.translation_status,
                "articles": [],
            }

            for article in chapter.articles:
                article_data = {
                    "article_id": article.article_id,
                    "article_number": article.article_number,
                    "global_article_number": article.global_article_number,
                    "title_chinese": article.title_chinese,
                    "title_pinyin": article.title_pinyin,
                    "title_english": article.title_english,
                    "law_text": {
                        "chinese": article.law_text_chinese,
                        "english": article.law_text_english,
                    },
                    "commentary": {
                        "chinese": article.commentary_chinese,
                        "english": article.commentary_english,
                    },
                    "annotations": [
                        {"chinese": a.chinese, "english": a.english}
                        for a in article.annotations
                    ],
                    "qa_pairs": [
                        {
                            "question_chinese": qa.question_chinese,
                            "question_english": qa.question_english,
                            "answer_chinese": qa.answer_chinese,
                            "answer_english": qa.answer_english,
                        }
                        for qa in article.qa_pairs
                    ],
                    "footnotes": {
                        "chinese": article.footnotes_chinese,
                        "english": article.footnotes_english,
                    }
                    if article.footnotes_chinese
                    else None,
                    "translation_status": article.translation_status,
                    "translation_errors": article.translation_errors,
                }
                chapter_data["articles"].append(article_data)

            data["chapters"].append(chapter_data)

        return data

    def save_json(self, chapters: List[Chapter], failed_articles: List) -> Path:
        """Save JSON to file."""
        data = self.generate_json(chapters, failed_articles)
        filepath = self.output_dir / "tang_code.json"

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        return filepath


# ============================================================================
# Main Translator
# ============================================================================


class TangCodeTranslator:
    """Main orchestrator for Tang Code translation."""

    def __init__(self, config: dict):
        self.config = config
        self.setup_logging()
        self.logger = logging.getLogger("translator")

        self.ollama = OllamaClient(
            config["ollama_url"], config["model"], config["timeout"]
        )
        self.parser = EPUBParser(config["epub_path"], config["extract_dir"])
        self.progress = ProgressTracker(config["progress_file"])
        self.md_gen = MarkdownGenerator(config["output_dir"])
        self.json_gen = JSONGenerator(config["output_dir"])

        self.chapters: List[Chapter] = []

        # Graceful shutdown handling
        self.shutdown_requested = False
        signal.signal(signal.SIGINT, self._handle_shutdown)
        signal.signal(signal.SIGTERM, self._handle_shutdown)

    def _handle_shutdown(self, signum, frame):
        """Handle shutdown signal gracefully."""
        sig_name = "SIGINT (Ctrl+C)" if signum == signal.SIGINT else "SIGTERM"
        self.logger.info("")
        self.logger.info("=" * 60)
        self.logger.info(f"{sig_name} received - graceful shutdown initiated")
        self.logger.info("Finishing current article, then saving progress...")
        self.logger.info("=" * 60)
        self.shutdown_requested = True

    def _save_partial_results(self):
        """Save current progress as partial results."""
        if self.chapters:
            # Save index with current chapters
            index_path = self.md_gen.save_index(self.chapters)
            self.logger.info(f"Saved partial index: {index_path}")

            # Save JSON with current chapters
            json_path = self.json_gen.save_json(
                self.chapters, self.progress.progress.get("failed_articles", [])
            )
            self.logger.info(f"Saved partial JSON: {json_path}")

        stats = self.progress.get_stats()
        self.logger.info("")
        self.logger.info("=" * 60)
        self.logger.info("GRACEFUL SHUTDOWN COMPLETE")
        self.logger.info("=" * 60)
        self.logger.info(f"Articles completed: {stats['completed']}")
        self.logger.info(f"Articles failed: {stats['failed']}")
        self.logger.info(f"Chapters completed: {stats['chapters_done']}")
        self.logger.info("")
        self.logger.info("To resume: python3 translate.py")
        self.logger.info("To check status: python3 translate.py --status")

    def _load_completed_chapters(self) -> List[Chapter]:
        """Reload completed chapters from disk for resume."""
        chapters = []
        translated_dir = Path(self.config["output_dir"])

        if not translated_dir.exists():
            return chapters

        # Find all chapter directories
        chapter_dirs = sorted(translated_dir.glob("chapter_*"))

        for chapter_dir in chapter_dirs:
            # Extract chapter number from directory name
            match = re.match(r"chapter_(\d+)", chapter_dir.name)
            if not match:
                continue

            chapter_num = int(match.group(1))
            chapter = self.md_gen.load_chapter_from_disk(chapter_num)

            if chapter and chapter.articles:
                chapters.append(chapter)
                self.logger.debug(
                    f"Loaded chapter {chapter_num} from disk ({len(chapter.articles)} articles)"
                )

        return chapters

    def show_status(self):
        """Display current translation progress."""
        stats = self.progress.get_detailed_stats()
        estimate = self.progress.estimate_remaining()

        # Count files on disk
        translated_dir = Path(self.config["output_dir"])
        article_files = list(translated_dir.glob("chapter_*/article_*.md"))
        chapter_dirs = [d for d in translated_dir.glob("chapter_*") if d.is_dir()]

        print()
        print("=" * 60)
        print("TANG CODE TRANSLATION - STATUS")
        print("=" * 60)
        print()
        print(f"Progress File: {self.config['progress_file']}")
        print(f"Output Directory: {self.config['output_dir']}")
        print()
        print("--- Progress ---")
        print(f"Chapters with content: {len(chapter_dirs)}/31")
        print(f"Article files on disk: {len(article_files)}")
        print(f"Articles completed (tracked): {stats['completed']}")
        print(f"Articles failed: {stats['failed']}")
        print(f"Progress: {estimate['percent']:.1f}%")
        print()

        if stats.get("last_updated"):
            print(f"Last activity: {stats['last_updated']}")
        if stats.get("current_chapter"):
            print(f"Last chapter: {stats['current_chapter']}")
        if stats.get("current_article"):
            print(f"Last article: {stats['current_article']}")
        print()

        if estimate["remaining"] > 0:
            print("--- Estimate ---")
            print(f"Remaining articles: {estimate['remaining']}")
            print(f"Estimated time: ~{estimate['est_hours']:.1f} hours")
            print()

        if stats.get("failed_articles"):
            print("--- Failed Articles ---")
            for fail in stats["failed_articles"][-5:]:  # Show last 5
                print(f"  - {fail['article_id']}: {fail['error'][:50]}...")
            if len(stats["failed_articles"]) > 5:
                print(f"  ... and {len(stats['failed_articles']) - 5} more")
            print()

        print("--- Commands ---")
        print("Resume translation:  python3 translate.py")
        print("Start fresh:         python3 translate.py --no-resume")
        print("Generate JSON only:  python3 translate.py --generate-json")
        print()
        print("=" * 60)
        print()

    def setup_logging(self):
        """Configure logging to file and console."""
        log_format = "%(asctime)s %(levelname)-5s [%(name)s] %(message)s"

        # File handler
        file_handler = logging.FileHandler(self.config["log_file"], encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(logging.Formatter(log_format))

        # Console handler
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-5s %(message)s", "%H:%M:%S")
        )

        # Root logger
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.DEBUG)
        root_logger.addHandler(file_handler)
        root_logger.addHandler(console_handler)

    def run(self, chapter_filter: Optional[int] = None, resume: bool = True) -> bool:
        """Run the translation process."""
        self.logger.info("=" * 60)
        self.logger.info("Tang Code Translation Starting")
        self.logger.info(f"Model: {self.config['model']}")
        self.logger.info(f"Timeout: {self.config['timeout']}s per request")
        self.logger.info(f"Resume mode: {resume}")
        self.logger.info("=" * 60)
        self.logger.info("Press Ctrl+C to stop gracefully at any time")
        self.logger.info("=" * 60)

        # Health check
        if not self.ollama.health_check():
            self.logger.error("Ollama health check failed. Is Ollama running?")
            self.logger.error(f"Expected model: {self.config['model']}")
            return False
        self.logger.info("Ollama health check: OK")

        # Extract EPUB
        if not self.parser.extract_epub():
            return False

        # On resume, load previously completed chapters from disk
        if resume:
            self.chapters = self._load_completed_chapters()
            if self.chapters:
                self.logger.info(
                    f"Loaded {len(self.chapters)} previously completed chapters from disk"
                )
                total_loaded_articles = sum(len(c.articles) for c in self.chapters)
                self.logger.info(f"Total articles loaded: {total_loaded_articles}")

        # Get chapter files
        chapter_files = self.parser.get_chapter_files()
        self.logger.info(f"Found {len(chapter_files)} chapter files")

        # Filter chapters if specified
        if chapter_filter is not None:
            chapter_files = [
                f
                for f in chapter_files
                if f"c{chapter_filter}_" in f.name
                or f.name == f"c{chapter_filter}.xhtml"
            ]
            if not chapter_files:
                self.logger.error(f"No chapter file found for chapter {chapter_filter}")
                return False
            self.logger.info(f"Filtering to chapter {chapter_filter} only")

        # Process chapters
        global_article_offset = 0
        start_time = time.time()

        for i, chapter_file in enumerate(chapter_files):
            # Check for shutdown request at chapter level
            if self.shutdown_requested:
                self.logger.info("Shutdown requested - stopping before next chapter")
                self._save_partial_results()
                return True

            # Determine chapter number from filename
            match = re.match(r"c(\d+)", chapter_file.stem)
            chapter_num = int(match.group(1)) if match else i

            # Skip if chapter already fully completed (check progress)
            chapter_id = f"c{chapter_num}"
            if resume and chapter_id in self.progress.progress.get(
                "chapters_completed", []
            ):
                self.logger.info(f"Chapter {chapter_num} already completed, skipping")
                global_article_offset += self._get_chapter_article_count(chapter_num)
                continue

            self.logger.info(f"\n{'=' * 60}")
            self.logger.info(f"Processing Chapter {chapter_num}: {chapter_file.name}")
            self.logger.info(f"{'=' * 60}")

            # Parse chapter
            chapter = self.parser.parse_chapter(
                chapter_file, chapter_num, global_article_offset
            )
            self.logger.info(f"Found {chapter.article_count} articles")

            # Translate chapter title (unless we have it from disk)
            existing_chapter = self._find_loaded_chapter(chapter_num)
            if existing_chapter and existing_chapter.title_english:
                chapter.title_english = existing_chapter.title_english
                self.logger.info(f"Using cached chapter title: {chapter.title_english}")
            elif chapter.title_chinese:
                self.logger.info(f"Translating chapter title: {chapter.title_chinese}")
                pinyin, english, success, _ = self.ollama.get_pinyin_and_translation(
                    chapter.title_chinese
                )
                if success:
                    chapter.title_english = f"Chapter {chapter_num}: {english}"
                else:
                    chapter.title_english = (
                        f"Chapter {chapter_num}: {chapter.title_chinese}"
                    )

            # Save chapter metadata first
            self.md_gen.save_chapter_meta(chapter)
            self.logger.info(
                f"Created chapter directory: chapter_{chapter.chapter_number:02d}/"
            )

            # Translate articles
            self.progress.set_current(chapter.chapter_id)
            articles_translated_this_session = 0

            for article in chapter.articles:
                # Check for shutdown request before each article
                if self.shutdown_requested:
                    self.logger.info(
                        "Shutdown requested - stopping after completing current chapter state"
                    )
                    # Update chapter status with what we have
                    self._update_chapter_status(chapter)
                    self.md_gen.update_chapter_meta_status(chapter)
                    # Don't mark chapter complete since we didn't finish
                    if chapter not in self.chapters:
                        self.chapters.append(chapter)
                    self._save_partial_results()
                    return True

                if resume and self.progress.is_article_complete(article.article_id):
                    self.logger.info(
                        f"[{article.article_id}] Already translated, skipping"
                    )
                    continue

                self.translate_article(article, chapter)
                articles_translated_this_session += 1

                # Save article immediately after translation
                article_path = self.md_gen.save_article(chapter, article)
                self.logger.info(f"[{article.article_id}] Saved: {article_path}")

                # Update progress after each article
                if article.translation_status == "complete":
                    self.progress.mark_article_complete(article.article_id)
                else:
                    self.progress.mark_article_failed(
                        article.article_id, "; ".join(article.translation_errors)
                    )

            # Update chapter status
            self._update_chapter_status(chapter)

            # Update chapter meta with final status
            self.md_gen.update_chapter_meta_status(chapter)
            self.logger.info(
                f"Chapter {chapter.chapter_number} status: {chapter.translation_status}"
            )
            self.logger.info(
                f"Articles translated this session: {articles_translated_this_session}"
            )

            self.progress.mark_chapter_complete(chapter.chapter_id)

            # Add to chapters list if not already there
            if not self._find_loaded_chapter(chapter_num):
                self.chapters.append(chapter)
            else:
                # Replace with updated version
                self.chapters = [
                    c for c in self.chapters if c.chapter_number != chapter_num
                ]
                self.chapters.append(chapter)

            # Sort chapters by number
            self.chapters.sort(key=lambda c: c.chapter_number)

            global_article_offset += chapter.article_count

            # Save partial JSON after each chapter (for robustness)
            json_path = self.json_gen.save_json(
                self.chapters, self.progress.progress.get("failed_articles", [])
            )
            self.logger.info(
                f"Updated tang_code.json ({len(self.chapters)} chapters, "
                f"{sum(len(c.articles) for c in self.chapters)} articles)"
            )

        # Generate final index
        index_path = self.md_gen.save_index(self.chapters)
        self.logger.info(f"Saved index: {index_path}")

        # Generate final JSON
        json_path = self.json_gen.save_json(
            self.chapters, self.progress.progress.get("failed_articles", [])
        )
        self.logger.info(f"Saved final JSON: {json_path}")

        # Summary
        elapsed = time.time() - start_time
        stats = self.progress.get_stats()

        self.logger.info("\n" + "=" * 60)
        self.logger.info("TRANSLATION COMPLETE")
        self.logger.info("=" * 60)
        self.logger.info(f"Time elapsed: {elapsed / 60:.1f} minutes")
        self.logger.info(f"Articles translated: {stats['completed']}")
        self.logger.info(f"Articles failed: {stats['failed']}")
        self.logger.info(f"Output directory: {self.config['output_dir']}")

        return True

    def _update_chapter_status(self, chapter: Chapter):
        """Update chapter translation status based on article statuses."""
        failed_count = sum(
            1 for a in chapter.articles if a.translation_status == "failed"
        )
        if failed_count == 0:
            chapter.translation_status = "complete"
        elif failed_count == len(chapter.articles):
            chapter.translation_status = "failed"
        else:
            chapter.translation_status = "partial"

    def _find_loaded_chapter(self, chapter_num: int) -> Optional[Chapter]:
        """Find a chapter in the loaded chapters list."""
        for chapter in self.chapters:
            if chapter.chapter_number == chapter_num:
                return chapter
        return None

    def _get_chapter_article_count(self, chapter_num: int) -> int:
        """Get article count for a chapter (from disk or estimate)."""
        chapter = self._find_loaded_chapter(chapter_num)
        if chapter:
            return chapter.article_count
        # Try loading from disk
        loaded = self.md_gen.load_chapter_from_disk(chapter_num)
        if loaded:
            return loaded.article_count
        return 0  # Unknown

    def translate_article(self, article: Article, chapter: Chapter):
        """Translate a single article."""
        self.logger.info(f"[{article.article_id}] Translating: {article.title_chinese}")
        self.progress.set_current(chapter.chapter_id, article.article_id)

        errors = []

        # Context for translation
        context = {
            "chapter_num": chapter.chapter_number,
            "chapter_title": chapter.title_chinese,
            "article_num": article.article_number,
            "article_title": article.title_chinese,
        }

        # 1. Translate title (get pinyin too)
        self.logger.info(
            f"[{article.article_id}] Getting title pinyin and translation..."
        )
        pinyin, english, success, error = self.ollama.get_pinyin_and_translation(
            article.title_chinese
        )
        if success:
            article.title_pinyin = pinyin
            article.title_english = english
        else:
            errors.append(f"Title: {error}")
            article.title_english = article.title_chinese

        # 2. Translate law text
        if article.law_text_chinese:
            self.logger.info(
                f"[{article.article_id}] Translating law text ({len(article.law_text_chinese)} chars)..."
            )
            context["section_type"] = "law_text"
            translation, success, error = self.ollama.translate(
                article.law_text_chinese, context
            )
            if success:
                article.law_text_english = translation
            else:
                errors.append(f"Law text: {error}")
                self.logger.error(f"[{article.article_id}] Law text FAILED: {error}")

        # 3. Translate annotations
        for i, annot in enumerate(article.annotations):
            self.logger.info(
                f"[{article.article_id}] Translating annotation {i + 1}/{len(article.annotations)}..."
            )
            context["section_type"] = "annotation"
            translation, success, error = self.ollama.translate(annot.chinese, context)
            if success:
                annot.english = translation
                annot.translation_status = "complete"
            else:
                annot.error = error
                annot.translation_status = "failed"
                errors.append(f"Annotation {i + 1}: {error}")

        # 4. Translate commentary
        if article.commentary_chinese:
            self.logger.info(
                f"[{article.article_id}] Translating commentary ({len(article.commentary_chinese)} chars)..."
            )
            context["section_type"] = "commentary"
            translation, success, error = self.ollama.translate(
                article.commentary_chinese, context
            )
            if success:
                article.commentary_english = translation
            else:
                errors.append(f"Commentary: {error}")
                self.logger.error(f"[{article.article_id}] Commentary FAILED: {error}")

        # 5. Translate Q&A pairs
        for i, qa in enumerate(article.qa_pairs):
            self.logger.info(
                f"[{article.article_id}] Translating Q&A pair {i + 1}/{len(article.qa_pairs)}..."
            )

            context["section_type"] = "question"
            translation, success, error = self.ollama.translate(
                qa.question_chinese, context
            )
            if success:
                qa.question_english = translation
            else:
                errors.append(f"Q&A {i + 1} question: {error}")

            context["section_type"] = "answer"
            translation, success, error = self.ollama.translate(
                qa.answer_chinese, context
            )
            if success:
                qa.answer_english = translation
                qa.translation_status = "complete"
            else:
                qa.error = error
                qa.translation_status = "failed"
                errors.append(f"Q&A {i + 1} answer: {error}")

        # 6. Translate footnotes
        if article.footnotes_chinese:
            self.logger.info(f"[{article.article_id}] Translating footnotes...")
            context["section_type"] = "footnote"
            translation, success, error = self.ollama.translate(
                article.footnotes_chinese, context
            )
            if success:
                article.footnotes_english = translation
            else:
                errors.append(f"Footnotes: {error}")

        # Set final status
        article.translation_errors = errors
        if errors:
            article.translation_status = "failed" if len(errors) > 2 else "partial"
            self.logger.warning(
                f"[{article.article_id}] Completed with {len(errors)} error(s)"
            )
        else:
            article.translation_status = "complete"
            self.logger.info(f"[{article.article_id}] Complete")


# ============================================================================
# CLI Entry Point
# ============================================================================


def main():
    arg_parser = argparse.ArgumentParser(
        description="Translate Tang Code (唐律疏議) from Traditional Chinese to English",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 translate.py                  # Resume translation (default)
  python3 translate.py --no-resume      # Start fresh
  python3 translate.py --chapter 1      # Translate only chapter 1
  python3 translate.py --status         # Check progress
  python3 translate.py --generate-json  # Generate JSON from existing files

The translation can be safely interrupted with Ctrl+C at any time.
Progress is saved after each article and can be resumed.
        """,
    )
    arg_parser.add_argument(
        "--chapter", "-c", type=int, help="Translate only specified chapter number"
    )
    arg_parser.add_argument(
        "--resume",
        action="store_true",
        default=True,
        help="Resume from checkpoint (default: True)",
    )
    arg_parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Start fresh, ignore checkpoint and previous output",
    )
    arg_parser.add_argument(
        "--status",
        action="store_true",
        help="Show translation progress without running",
    )
    arg_parser.add_argument(
        "--generate-json",
        action="store_true",
        help="Generate JSON from existing translated articles",
    )

    args = arg_parser.parse_args()

    # Handle --status command (no logging setup needed)
    if args.status:
        # Minimal setup for status check
        progress = ProgressTracker(CONFIG["progress_file"])
        translator = TangCodeTranslator.__new__(TangCodeTranslator)
        translator.config = CONFIG
        translator.progress = progress
        translator.md_gen = MarkdownGenerator(CONFIG["output_dir"])
        translator.chapters = []
        translator.show_status()
        return 0

    # Handle --generate-json command
    if args.generate_json:
        print("Generating JSON from existing translations...")
        translator = TangCodeTranslator.__new__(TangCodeTranslator)
        translator.config = CONFIG
        translator.md_gen = MarkdownGenerator(CONFIG["output_dir"])
        translator.json_gen = JSONGenerator(CONFIG["output_dir"])
        translator.progress = ProgressTracker(CONFIG["progress_file"])
        translator.chapters = []
        translator.logger = logging.getLogger("translator")

        # Load all chapters from disk
        chapters = translator._load_completed_chapters()
        if chapters:
            json_path = translator.json_gen.save_json(
                chapters, translator.progress.progress.get("failed_articles", [])
            )
            print(f"Generated JSON with {len(chapters)} chapters: {json_path}")

            # Also generate index
            index_path = translator.md_gen.save_index(chapters)
            print(f"Generated index: {index_path}")
            return 0
        else:
            print("No completed chapters found in translated/ directory")
            return 1

    # Handle --no-resume (clean start)
    if args.no_resume:
        import shutil

        # Clean up previous output
        output_dir = Path(CONFIG["output_dir"])
        progress_file = Path(CONFIG["progress_file"])

        if output_dir.exists():
            print(f"Removing existing output directory: {output_dir}")
            shutil.rmtree(output_dir)

        if progress_file.exists():
            print(f"Removing existing progress file: {progress_file}")
            progress_file.unlink()

    resume = not args.no_resume

    # Full translation run
    translator = TangCodeTranslator(CONFIG)
    success = translator.run(chapter_filter=args.chapter, resume=resume)

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
