#!/usr/bin/env python3
# /// script
# dependencies = [
#   "fastapi>=0.104.0",
#   "fastmcp>=2.14.0,<3.0.0",
#   "uvicorn>=0.24.0",
#   "sqlmodel>=0.0.14,<0.1.0",
#   "jinja2>=3.1.0",
#   "python-multipart>=0.0.6",
#   "pytest>=7.0.0",
#   "httpx>=0.24.0",
#   "beautifulsoup4>=4.12.0"
# ]
# ///

"""
FastAPI + HTMX Kanban Board for Todo MCP Server

A modern web interface for the todo database that AI assistants use via MCP.
Features beautiful Jira/Trello-style cards with drag-and-drop functionality.

Usage: uv run kanban_web.py --project-dir /path/to/project
"""

import argparse
import html
import ipaddress
import socket
import sys
import pathlib
from datetime import datetime
from typing import Optional, Sequence, cast
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Form, HTTPException, Depends
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
import uvicorn
from sqlmodel import SQLModel, create_engine, Session, select
from utc_timestamp import utc_now

from todo_mcp import (
    Priority,
    Status,
    Todo,
    DependencyRejected,
    TodoDependency as TodoDependency,
    check_new_dependency,
    delete_todo_with_dependencies,
    run_migrations,
)


# Global database engine
engine = None


def get_session():
    """Dependency to get database session"""
    with Session(engine) as session:
        yield session


# FastAPI app
app = FastAPI(title="Todo Kanban Board", description="Modern kanban interface for todo management")

# Hostnames the board may be opened under; IP address literals are always accepted.
allowed_hostnames = {"localhost"}


def _is_ip_address(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return True


def is_allowed_host(host_header: str) -> bool:
    """Whether a Host header names this server rather than a domain rebound to its address."""
    try:
        hostname = urlsplit(f"//{host_header}").hostname
    except ValueError:
        return False
    return hostname is not None and (hostname in allowed_hostnames or _is_ip_address(hostname))


def allow_hostnames(host: str, extra: list[str]) -> None:
    """Accept the names this server is reachable under when bound to ``host``."""
    allowed_hostnames.update(name.lower() for name in [host, *extra])
    if host != "localhost" and not (_is_ip_address(host) and ipaddress.ip_address(host).is_loopback):
        machine = socket.gethostname().lower()
        allowed_hostnames.update({machine, f"{machine.split('.')[0]}.local"})


@app.middleware("http")
async def reject_foreign_requests(request: Request, call_next):
    """Refuse rebound hostnames and state changes sent by other websites."""
    host = request.headers.get("host", "")
    if not is_allowed_host(host):
        return PlainTextResponse("Invalid host header", status_code=400)
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin is not None:
        if origin.partition("://")[2].lower() != host.lower():
            return PlainTextResponse("Cross-origin request refused", status_code=403)
    return await call_next(request)


# HTML Templates (embedded in code to keep single file)
HTML_BASE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Todo Kanban Board</title>
    <script src="https://unpkg.com/htmx.org@1.9.10"></script>
    <script src="https://unpkg.com/sortablejs@1.15.0/Sortable.min.js"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap');

        :root {
            --color-canvas: #F8FAFC;
            --color-surface: #FFFFFF;
            --color-subtle: #F1F5F9;
            --color-border: #E2E8F0;
            --color-text: #0F172A;
            --color-text-muted: #475569;
            --color-primary: #4F46E5;
            --color-primary-hover: #4338CA;
            --color-on-primary: #FFFFFF;
            --color-danger: #E11D48;
            --color-danger-text: #BE123C;
            --color-warning: #F59E0B;
            --color-warning-text: #B45309;
            --color-success: #10B981;
            --color-success-text: #047857;
            --color-backdrop: rgba(15, 23, 42, 0.45);

            --font-sans: 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif;
            --font-mono: 'JetBrains Mono', ui-monospace, 'SF Mono', Menlo, monospace;
            --text-xs: 0.75rem;
            --text-sm: 0.875rem;
            --text-md: 1.125rem;
            --text-lg: 1.25rem;

            --space-1: 0.25rem;
            --space-2: 0.5rem;
            --space-3: 0.75rem;
            --space-4: 1rem;
            --space-6: 1.5rem;
            --space-8: 2rem;

            --radius-sm: 6px;
            --radius-md: 8px;
            --radius-lg: 12px;
            --radius-pill: 999px;

            --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.04);
            --shadow-md: 0 4px 12px rgba(0, 0, 0, 0.03);
            --shadow-hover: 0 10px 15px -3px rgba(0, 0, 0, 0.04);
            --shadow-modal: 0 20px 40px -8px rgba(15, 23, 42, 0.2);
        }

        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: var(--font-sans);
            background: var(--color-canvas);
            color: var(--color-text);
            font-size: var(--text-sm);
            line-height: 1.5;
            min-height: 100vh;
            overflow-x: auto;
        }

        .header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: var(--space-6);
            margin-bottom: var(--space-6);
        }

        .header h1 {
            font-size: var(--text-lg);
            font-weight: 600;
            margin-bottom: var(--space-1);
        }

        .header p {
            font-size: var(--text-sm);
            color: var(--color-text-muted);
            font-weight: 400;
        }

        .container {
            max-width: 1400px;
            margin: 0 auto;
            padding: var(--space-6) var(--space-8);
        }

        .controls {
            display: flex;
            align-items: center;
            justify-content: flex-end;
            gap: var(--space-3);
            flex-shrink: 0;
        }

        .priority-filter {
            display: flex;
            align-items: center;
            gap: var(--space-2);
        }

        .priority-filter .form-select {
            width: 150px;
        }

        .priority-filter .form-label {
            margin-bottom: 0;
            font-size: var(--text-xs);
        }

        .btn {
            background: var(--color-primary);
            color: var(--color-on-primary);
            border: 1px solid var(--color-primary);
            padding: var(--space-2) var(--space-4);
            border-radius: var(--radius-md);
            font-family: var(--font-sans);
            font-size: var(--text-sm);
            font-weight: 500;
            cursor: pointer;
            transition: background-color 0.15s ease, border-color 0.15s ease;
            text-decoration: none;
            display: inline-block;
        }

        .btn:hover {
            background: var(--color-primary-hover);
            border-color: var(--color-primary-hover);
        }

        .btn-secondary {
            background: var(--color-surface);
            border-color: var(--color-border);
            color: var(--color-text);
        }

        .btn-secondary:hover {
            background: var(--color-subtle);
            border-color: var(--color-border);
        }

        .btn-danger {
            background: var(--color-surface);
            border-color: var(--color-danger);
            color: var(--color-danger-text);
        }

        .btn-danger:hover {
            background: var(--color-subtle);
            border-color: var(--color-danger);
        }

        .kanban-board {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: var(--space-6);
            min-height: 600px;
        }

        .kanban-column {
            background: var(--color-subtle);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-lg);
            padding: var(--space-4);
        }

        .column-header {
            display: flex;
            gap: var(--space-2);
            align-items: center;
            margin-bottom: var(--space-4);
        }

        .column-title {
            font-size: var(--text-xs);
            font-weight: 600;
            color: var(--color-text-muted);
            text-transform: uppercase;
            letter-spacing: 0.06em;
        }

        .item-count {
            background: var(--color-surface);
            color: var(--color-text-muted);
            padding: 0 var(--space-2);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-pill);
            font-size: var(--text-xs);
            font-weight: 500;
        }

        .todo-card {
            background: var(--color-surface);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-md);
            padding: var(--space-3) var(--space-4);
            margin-bottom: var(--space-3);
            box-shadow: var(--shadow-sm);
            cursor: grab;
            transition: box-shadow 0.15s ease;
            position: relative;
        }

        .todo-card:hover {
            box-shadow: var(--shadow-hover);
        }

        .card-header {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            margin-bottom: var(--space-3);
        }

        .card-title {
            font-weight: 500;
            color: var(--color-text);
            font-size: var(--text-sm);
            line-height: 1.4;
            flex: 1;
            margin-right: var(--space-2);
            min-width: 0;
            overflow-wrap: anywhere;
        }

        .card-id {
            flex-shrink: 0;
            color: var(--color-text-muted);
            font-size: var(--text-xs);
            font-family: var(--font-mono);
        }

        .card-tags {
            display: flex;
            flex-wrap: wrap;
            gap: var(--space-1);
            margin-bottom: var(--space-3);
        }

        .tag {
            max-width: 100%;
            overflow-wrap: anywhere;
            padding: 0 var(--space-2);
            border-radius: var(--radius-sm);
            font-size: var(--text-xs);
            color: var(--color-text-muted);
            background-color: var(--color-subtle);
            border: 1px solid var(--color-border);
            font-family: var(--font-mono);
        }

        .card-footer {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: var(--space-2);
            padding-top: var(--space-2);
            border-top: 1px solid var(--color-border);
        }

        .priority-indicator {
            display: flex;
            align-items: center;
            gap: var(--space-2);
            font-size: var(--text-xs);
            color: var(--color-text-muted);
        }

        .card-footer .priority-indicator {
            margin-left: auto;
        }

        .priority-indicator.high { color: var(--color-danger-text); }
        .priority-indicator.medium { color: var(--color-warning-text); }
        .priority-indicator.low { color: var(--color-success-text); }

        .priority-dot {
            flex-shrink: 0;
            width: 8px;
            height: 8px;
            border-radius: var(--radius-pill);
        }

        .priority-dot.high { background-color: var(--color-danger); }
        .priority-dot.medium { background-color: var(--color-warning); }
        .priority-dot.low { background-color: var(--color-success); }

        .card-actions {
            display: flex;
            gap: var(--space-2);
            opacity: 0;
            transition: opacity 0.2s ease;
        }

        .todo-card:hover .card-actions,
        .todo-card:focus-within .card-actions {
            opacity: 1;
        }

        :focus-visible,
        .todo-card:focus-visible {
            outline: 2px solid var(--color-primary);
            outline-offset: 2px;
        }

        .form-input:focus-visible,
        .form-select:focus-visible,
        .form-textarea:focus-visible {
            outline-offset: 0;
            border-color: var(--color-primary);
        }

        .status-message {
            min-height: 1.25rem;
            margin-top: var(--space-2);
            color: var(--color-text-muted);
            font-size: var(--text-xs);
        }

        .btn-sm {
            padding: var(--space-1) var(--space-2);
            font-size: var(--text-xs);
            background: var(--color-surface);
            color: var(--color-text);
            border: 1px solid var(--color-border);
        }

        .btn-sm:hover {
            background: var(--color-subtle);
            border-color: var(--color-border);
            color: var(--color-danger-text);
        }

        .due-date {
            color: var(--color-text-muted);
            font-size: var(--text-xs);
            display: flex;
            align-items: center;
            gap: var(--space-1);
        }

        .due-date svg {
            width: var(--space-4);
            height: var(--space-4);
            flex-shrink: 0;
        }

        .modal {
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: var(--color-backdrop);
            z-index: 1000;
            -webkit-backdrop-filter: blur(2px);
            backdrop-filter: blur(2px);
        }

        .modal.show {
            display: flex;
            align-items: center;
            justify-content: center;
        }

        .modal-content {
            background: var(--color-surface);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-lg);
            padding: 0;
            max-width: 600px;
            width: 90%;
            max-height: 90vh;
            display: flex;
            flex-direction: column;
            overflow: hidden;
            box-shadow: var(--shadow-modal);
        }

        .modal-header,
        .modal-body,
        .modal-footer {
            padding: var(--space-4) var(--space-6);
        }

        .modal-header {
            border-bottom: 1px solid var(--color-border);
        }

        .modal-body {
            overflow-y: auto;
            flex: 1 1 auto;
        }

        .modal-footer {
            display: flex;
            gap: var(--space-3);
            justify-content: flex-end;
            border-top: 1px solid var(--color-border);
            background: var(--color-canvas);
        }

        .modal-header h2 {
            font-size: var(--text-md);
            font-weight: 600;
            line-height: 1.4;
            overflow-wrap: anywhere;
        }

        .modal-detail {
            display: flex;
            flex-direction: column;
            min-height: 0;
            flex: 1 1 auto;
        }

        .modal-form {
            display: flex;
            flex-direction: column;
            min-height: 0;
            flex: 1 1 auto;
        }

        .detail-id {
            display: inline-block;
            margin-bottom: var(--space-1);
            padding: 0 var(--space-2);
            background: var(--color-subtle);
            border-radius: var(--radius-sm);
            font-family: var(--font-mono);
            font-size: var(--text-xs);
            color: var(--color-text-muted);
        }

        .detail-meta {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: var(--space-4);
            padding: var(--space-4);
            margin-bottom: var(--space-4);
            background: var(--color-canvas);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-md);
        }

        .detail-meta .wide {
            grid-column: 1 / -1;
        }

        .detail-value {
            color: var(--color-text);
            overflow-wrap: anywhere;
        }

        .detail-section {
            margin-bottom: var(--space-4);
        }

        .detail-text {
            padding: var(--space-3) var(--space-4);
            background: var(--color-surface);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-md);
            color: var(--color-text);
            line-height: 1.5;
            white-space: pre-wrap;
            overflow-wrap: anywhere;
        }

        @media (max-width: 640px) {
            .detail-meta {
                grid-template-columns: 1fr;
            }
        }

        .form-group {
            margin-bottom: var(--space-4);
        }

        .form-label {
            display: block;
            margin-bottom: var(--space-2);
            font-size: var(--text-xs);
            font-weight: 500;
            color: var(--color-text-muted);
        }

        .form-input,
        .form-select,
        .form-textarea {
            width: 100%;
            padding: var(--space-2) var(--space-3);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-md);
            font-size: var(--text-sm);
            background: var(--color-surface);
            color: var(--color-text);
            font-family: var(--font-sans);
        }

        .form-textarea {
            min-height: 100px;
            resize: vertical;
        }

        .form-error {
            color: var(--color-danger-text, var(--color-danger));
            font-size: var(--text-sm);
            margin-bottom: var(--space-3);
        }

        .form-error:empty {
            display: none;
        }

        .sortable-ghost {
            opacity: 0.5;
            border: 1px dashed var(--color-primary);
        }

        .sortable-chosen {
            box-shadow: var(--shadow-hover);
        }

        @media (max-width: 1024px) {
            .header {
                flex-wrap: wrap;
                gap: var(--space-4);
            }

            .controls {
                flex-wrap: wrap;
                justify-content: flex-start;
                flex-shrink: 1;
            }

            .kanban-board {
                grid-template-columns: repeat(2, 1fr);
            }
        }

        @media (hover: none) {
            .card-actions {
                opacity: 1;
            }
        }

        @media (max-width: 640px) {
            .kanban-board {
                grid-template-columns: 1fr;
                min-height: 0;
            }

            .container {
                padding: var(--space-4);
            }

            .controls {
                width: 100%;
            }

            .priority-filter {
                flex: 1 1 100%;
            }

            .priority-filter .form-select {
                flex: 1;
                width: auto;
                min-width: 0;
            }

            .controls .btn {
                flex: 1 1 auto;
                min-height: 44px;
                text-align: center;
            }

            .modal-content {
                width: calc(100% - var(--space-4));
                max-height: calc(100vh - var(--space-4));
            }

            .modal-header,
            .modal-body,
            .modal-footer {
                padding: var(--space-3) var(--space-4);
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <header class="header">
            <div>
                <h1>Todo Kanban Board</h1>
                <p>Modern interface for AI assistant project management</p>
            </div>
            <div class="controls">
                <div class="priority-filter">
                    <label for="priorityFilter" class="form-label">Filter by Priority:</label>
                    <select id="priorityFilter" class="form-select"
                            onchange="filterByPriority()">
                        <option value="">All Priorities</option>
                        <option value="high">🔴 High</option>
                        <option value="medium">🟡 Medium</option>
                        <option value="low">🟢 Low</option>
                    </select>
                </div>
                <button class="btn btn-secondary" onclick="location.reload()">Refresh</button>
                <button class="btn" onclick="showCreateModal()">Create New Todo</button>
            </div>
        </header>

        <div class="kanban-board" id="kanban-board">
            {{ kanban_content | safe }}
        </div>
    </div>
    
    <!-- Create Todo Modal -->
    <div id="createModal" class="modal">
        <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="createModalTitle">
            <form class="modal-form" hx-post="/todos" hx-target="#kanban-board" hx-swap="innerHTML">
                <div class="modal-header"><h2 id="createModalTitle">Create New Todo</h2></div>
                <div class="modal-body">
                <div class="form-group">
                    <label class="form-label">Description</label>
                    <textarea name="description" class="form-input form-textarea" required 
                              placeholder="What needs to be done?"></textarea>
                </div>
                <div class="form-group">
                    <label class="form-label">Detailed Description (Optional)</label>
                    <textarea name="long_description" class="form-input form-textarea" 
                              style="min-height: 120px;" 
                              placeholder="Additional details, requirements, context, or notes..."></textarea>
                </div>
                <div class="form-group">
                    <label class="form-label">Priority</label>
                    <select name="priority" class="form-select">
                        <option value="medium">Medium</option>
                        <option value="high">High</option>
                        <option value="low">Low</option>
                    </select>
                </div>
                <div class="form-group">
                    <label class="form-label">Tags</label>
                    <input type="text" name="tags" class="form-input" placeholder="backend,feature,security">
                </div>
                <div class="form-group">
                    <label class="form-label">Due Date</label>
                    <input type="date" name="due_date" class="form-input">
                </div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" onclick="hideCreateModal()">Cancel</button>
                    <button type="submit" class="btn" onclick="hideCreateModal()">Create Todo</button>
                </div>
            </form>
        </div>
    </div>
    
    <!-- Detail View Modal -->
    <div id="detailModal" class="modal">
        <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="detailModalTitle">
            <div id="detailContent" class="modal-detail">
                <!-- Content will be populated by JavaScript -->
            </div>
            <div class="modal-footer">
                <button type="button" class="btn btn-secondary" onclick="hideDetailModal()">Close</button>
            </div>
        </div>
    </div>
    
    <script>
        // Modal functions
        function showCreateModal() {
            document.getElementById('createModal').classList.add('show');
        }
        
        function hideCreateModal() {
            document.getElementById('createModal').classList.remove('show');
        }
        
        // Render persisted todo content as text, never as markup
        function escapeHtml(value) {
            if (value === null || value === undefined) {
                return '';
            }
            return String(value)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        // Detail modal functions
        let detailTriggerId = null;
        let detailTodo = null;

        function showDetailModal(todoId) {
            // Prevent event bubbling from card click
            event.stopPropagation();
            detailTriggerId = todoId;
            
            // Fetch todo details
            fetch(`/todos/${todoId}/details`)
                .then(response => response.json())
                .then(todo => {
                    detailTodo = todo;
                    populateDetailModal(todo);
                    document.getElementById('detailModal').classList.add('show');
                    document.getElementById('detailStatus').focus();
                })
                .catch(error => {
                    console.error('Failed to fetch todo details:', error);
                });
        }
        
        function hideDetailModal() {
            document.getElementById('detailModal').classList.remove('show');
            const card = document.querySelector(`.todo-card[data-todo-id="${detailTriggerId}"]`);
            if (card) {
                card.focus();
            }
        }

        // Cards are role="button": Enter/Space open the modal (ignore keys aimed at the Delete button inside)
        function handleCardKeydown(event, todoId) {
            if (event.target !== event.currentTarget) {
                return;
            }
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                showDetailModal(todoId);
            }
        }

        function changeTodoStatus(todoId, selectEl) {
            const newStatus = selectEl.value;
            const message = document.getElementById('detailStatusMessage');
            const label = selectEl.options[selectEl.selectedIndex].text;
            fetch(`/todos/${todoId}/status`, {
                method: 'PUT',
                headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                body: `status=${encodeURIComponent(newStatus)}`
            }).then(response => {
                if (!response.ok) {
                    throw new Error(`HTTP ${response.status}`);
                }
                message.textContent = `Moved to ${label}.`;
                htmx.ajax('GET', '/kanban-board', {target: '#kanban-board', swap: 'innerHTML'});
            }).catch(error => {
                console.error('Failed to update todo status:', error);
                message.textContent = 'Could not change status. Try again.';
            });
        }
        
        function showEditForm() {
            const todo = detailTodo;
            const priorities = ['high', 'medium', 'low'];
            const priorityOptions = priorities.map(value =>
                `<option value="${escapeHtml(value)}"${value === todo.priority ? ' selected' : ''}>` +
                `${escapeHtml(value.charAt(0).toUpperCase() + value.slice(1))}</option>`
            ).join('');
            const longDescText = escapeHtml(todo.long_description);
            const tagsText = escapeHtml(todo.tags);
            const dueText = escapeHtml(todo.due_date);
            const descText = escapeHtml(todo.description);
            document.getElementById('detailContent').innerHTML = `
                <div class="modal-header"><h2 id="detailModalTitle">Edit #${Number(todo.id)}</h2></div>
                <form id="editForm" class="modal-form" onsubmit="submitEdit(event)" novalidate>
                    <div class="modal-body">
                    <div id="editError" class="form-error" role="alert"></div>
                    <div class="form-group">
                        <label class="form-label" for="editDescription">Description (required)</label>
                        <textarea id="editDescription" name="description" class="form-input form-textarea"
                                  required>${descText}</textarea>
                    </div>
                    <div class="form-group">
                        <label class="form-label" for="editLongDescription">Detailed Description</label>
                        <textarea id="editLongDescription" name="long_description"
                                  class="form-input form-textarea">${longDescText}</textarea>
                    </div>
                    <div class="form-group">
                        <label class="form-label" for="editPriority">Priority</label>
                        <select id="editPriority" name="priority" class="form-select">${priorityOptions}</select>
                    </div>
                    <div class="form-group">
                        <label class="form-label" for="editTags">Tags (comma-separated)</label>
                        <input type="text" id="editTags" name="tags" class="form-input" value="${tagsText}">
                    </div>
                    <div class="form-group">
                        <label class="form-label" for="editDueDate">Due Date</label>
                        <input type="date" id="editDueDate" name="due_date" class="form-input" value="${dueText}">
                    </div>
                    </div>
                    <div class="modal-footer">
                        <button type="button" class="btn btn-secondary" onclick="cancelEdit()">Cancel</button>
                        <button type="submit" id="editSave" class="btn">Save</button>
                    </div>
                </form>
            `;
            document.getElementById('editDescription').focus();
        }

        function cancelEdit() {
            populateDetailModal(detailTodo);
            document.getElementById('detailEditButton').focus();
        }

        function submitEdit(event) {
            event.preventDefault();
            const form = document.getElementById('editForm');
            const saveButton = document.getElementById('editSave');
            const errorBox = document.getElementById('editError');
            if (saveButton.disabled) {
                return;
            }
            saveButton.disabled = true;
            errorBox.textContent = '';
            const body = new URLSearchParams(new FormData(form)).toString();
            fetch(`/todos/${detailTodo.id}`, {
                method: 'PUT',
                headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                body: body
            }).then(response => response.json().catch(() => ({})).then(data => {
                if (!response.ok) {
                    const fallback = 'Please check the fields and try again.';
                    const detail = typeof data.detail === 'string' ? data.detail : fallback;
                    throw new Error(detail);
                }
                detailTodo = data;
                populateDetailModal(data);
                htmx.ajax('GET', '/kanban-board', {target: '#kanban-board', swap: 'innerHTML'});
                document.getElementById('detailEditButton').focus();
            })).catch(error => {
                saveButton.disabled = false;
                errorBox.textContent = `Could not save: ${error.message}`;
                document.getElementById('editDescription').focus();
            });
        }

        function refreshDetail(todoId, message) {
            return fetch(`/todos/${todoId}/details`)
                .then(response => response.json())
                .then(todo => {
                    detailTodo = todo;
                    populateDetailModal(todo);
                    const status = document.getElementById('detailDependencyMessage');
                    status.textContent = message;
                    const picker = document.getElementById('blockerPicker');
                    if (picker) {
                        picker.focus();
                    }
                });
        }

        function dependencyRequest(todoId, url, options, successMessage) {
            const status = document.getElementById('detailDependencyMessage');
            fetch(url, options).then(response => {
                if (response.ok) {
                    return refreshDetail(todoId, successMessage);
                }
                return response.json().then(body => {
                    status.textContent = typeof body.detail === 'string'
                        ? body.detail : 'Could not update dependencies.';
                });
            }).catch(error => {
                console.error('Failed to update dependencies:', error);
                status.textContent = 'Could not update dependencies. Try again.';
            });
        }

        function addBlocker(todoId) {
            const picker = document.getElementById('blockerPicker');
            if (!picker.value) {
                document.getElementById('detailDependencyMessage').textContent = 'Choose a blocking task first.';
                return;
            }
            dependencyRequest(todoId, `/todos/${todoId}/dependencies`, {
                method: 'POST',
                headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                body: `blocker_id=${encodeURIComponent(picker.value)}`
            }, 'Blocker added.');
        }

        function removeBlocker(todoId, blockerId) {
            dependencyRequest(todoId, `/todos/${todoId}/dependencies/${blockerId}`, {method: 'DELETE'},
                `Removed blocker #${blockerId}.`);
        }

        function populateDetailModal(todo) {
            // The details endpoint serializes UTC timestamps without an offset.
            const localTime = value => value ? new Date(value + 'Z').toLocaleString() : '';
            const priorityColors = {
                'high': 'var(--color-danger)',
                'medium': 'var(--color-warning)',
                'low': 'var(--color-success)'
            };
            
            const statusLabels = {
                'open': 'Open',
                'in_progress': 'In Progress',
                'done': 'Done',
                'cancelled': 'Cancelled'
            };
            
            const priorityColor = priorityColors[todo.priority] || 'var(--color-text-muted)';
            const statusOptions = Object.keys(statusLabels).map(value =>
                `<option value="${escapeHtml(value)}"${value === todo.status ? ' selected' : ''}>` +
                `${escapeHtml(statusLabels[value])}</option>`
            ).join('');
            
            let tagsHtml = '';
            if (todo.tags) {
                const tagElements = todo.tags.split(',').map(tag =>
                    `<span class="tag tag-${escapeHtml(tag.trim().toLowerCase())}">${escapeHtml(tag.trim())}</span>`
                ).join('');
                tagsHtml = `<div class="wide">
                    <div class="form-label">Tags</div>
                    <div style="display: flex; flex-wrap: wrap; gap: var(--space-1);">${tagElements}</div>
                </div>`;
            }

            let longDescHtml = '';
            if (todo.long_description) {
                const longDescText = escapeHtml(todo.long_description);
                longDescHtml = `
                    <div class="detail-section">
                        <div class="form-label">Detailed Description</div>
                        <div class="detail-text">${longDescText}</div>
                    </div>
                `;
            }

            let dueDateHtml = '';
            if (todo.due_date) {
                dueDateHtml = `<div>
                    <div class="form-label">Due Date</div>
                    <div class="detail-value">${escapeHtml(todo.due_date)}</div>
                </div>`;
            }

            const dependencyList = (items, removable) => {
                if (!items || items.length === 0) {
                    return `<div style="color: var(--color-text-muted);">None</div>`;
                }
                const rows = items.map(item =>
                    `<li><span style="font-family: var(--font-mono);">#${Number(item.id)}</span> ` +
                    `${escapeHtml(item.description)} ` +
                    `<span style="color: var(--color-text-muted);">(${escapeHtml(item.status)})</span>` +
                    (removable
                        ? ` <button type="button" class="btn btn-secondary"` +
                          ` aria-label="Remove blocker #${Number(item.id)}"` +
                          ` onclick="removeBlocker(${Number(todo.id)}, ${Number(item.id)})">Remove</button>`
                        : '') +
                    `</li>`
                ).join('');
                return `<ul style="margin: 0; padding-left: 1.25rem;">${rows}</ul>`;
            };
            const blockerOptions = `<option value="">Select a task…</option>` +
                (todo.blocker_candidates || []).map(item =>
                    `<option value="${Number(item.id)}">#${Number(item.id)} ${escapeHtml(item.description)}</option>`
                ).join('');
            const dependenciesHtml = `<div class="detail-section">
                    <div class="form-label">Blocked by</div>
                    ${dependencyList(todo.blocked_by, true)}
                    <div style="display: flex; gap: var(--space-2); margin-top: var(--space-2);">
                        <label class="form-label" for="blockerPicker"
                               style="margin: 0; white-space: nowrap;">Add blocker</label>
                        <select id="blockerPicker" class="form-select">${blockerOptions}</select>
                        <button type="button" class="btn btn-secondary"
                                onclick="addBlocker(${Number(todo.id)})">Add</button>
                    </div>
                    <div id="detailDependencyMessage" class="status-message" role="status" aria-live="polite"></div>
                </div>
                <div class="detail-section">
                    <div class="form-label">Blocks</div>
                    ${dependencyList(todo.blocks)}
                </div>`;

            const content = `
                <div class="modal-header" style="display: flex; justify-content: space-between; gap: var(--space-4);">
                    <div>
                        <span class="detail-id">#${Number(todo.id)}</span>
                        <h2 id="detailModalTitle">${escapeHtml(todo.description)}</h2>
                    </div>
                    <div>
                        <button type="button" id="detailEditButton" class="btn btn-secondary"
                                onclick="showEditForm()">Edit</button>
                    </div>
                </div>
                <div class="modal-body">
                    <div class="detail-meta">
                        <div>
                            <label class="form-label" for="detailStatus">Status</label>
                            <select id="detailStatus" class="form-select"
                                    onchange="changeTodoStatus(${Number(todo.id)}, this)">${statusOptions}</select>
                            <div id="detailStatusMessage" class="status-message" role="status"
                                 aria-live="polite"></div>
                        </div>
                        <div>
                            <div class="form-label">Priority</div>
                            <div style="display: flex; align-items: center; gap: var(--space-2);">
                                <span style="width: 8px; height: 8px; border-radius: var(--radius-pill);
                                             background: ${priorityColor};"></span>
                                <span class="detail-value"
                                      style="text-transform: capitalize;">${escapeHtml(todo.priority)}</span>
                            </div>
                        </div>
                        ${tagsHtml}
                        ${dueDateHtml}
                        <div>
                            <div class="form-label">Created</div>
                            <div class="detail-value">${localTime(todo.created_at)}</div>
                        </div>
                        <div>
                            <div class="form-label">Updated</div>
                            <div class="detail-value">${localTime(todo.updated_at)}</div>
                        </div>
                    </div>
                    ${longDescHtml}
                    ${dependenciesHtml}
                </div>
            `;

            document.getElementById('detailContent').innerHTML = content;
        }
        
        // Priority filtering function
        function filterByPriority() {
            const selectedPriority = document.getElementById('priorityFilter').value;
            const todoCards = document.querySelectorAll('.todo-card');
            
            todoCards.forEach(card => {
                if (selectedPriority === '') {
                    // Show all cards
                    card.style.display = 'block';
                } else {
                    // Check if card has the selected priority class
                    if (card.classList.contains(`priority-${selectedPriority}`)) {
                        card.style.display = 'block';
                    } else {
                        card.style.display = 'none';
                    }
                }
            });
            
            // Update column counts after filtering
            updateColumnCounts();
        }
        
        // Update column counts based on visible cards
        function updateColumnCounts() {
            const columns = document.querySelectorAll('.kanban-column');
            columns.forEach(column => {
                const visibleCards = column.querySelectorAll(
                    '.todo-card[style*="display: block"], .todo-card:not([style*="display: none"])'
                );
                const countElement = column.querySelector('.item-count');
                if (countElement) {
                    countElement.textContent = visibleCards.length;
                }
            });
        }
        
        // Initialize sortable columns
        function initializeSortable() {
            const columns = document.querySelectorAll('.todo-list');
            columns.forEach(column => {
                new Sortable(column, {
                    group: 'todos',
                    animation: 150,
                    ghostClass: 'sortable-ghost',
                    chosenClass: 'sortable-chosen',
                    onEnd: function(evt) {
                        const todoId = evt.item.dataset.todoId;
                        const newStatus = evt.to.dataset.status;
                        
                        // Update todo status via fetch (no HTMX to avoid DOM replacement)
                        fetch(`/todos/${todoId}/status`, {
                            method: 'PUT',
                            headers: {
                                'Content-Type': 'application/x-www-form-urlencoded',
                            },
                            body: `status=${newStatus}`
                        }).catch(error => {
                            console.error('Failed to update todo status:', error);
                            // Optionally revert the drag operation or show error
                        });
                    }
                });
            });
        }
        
        document.addEventListener('DOMContentLoaded', initializeSortable);
        
        // Reinitialize sortable after HTMX updates
        document.body.addEventListener('htmx:afterSwap', function(evt) {
            if (evt.target.id === 'kanban-board') {
                initializeSortable();
                // Reapply priority filter after content update
                filterByPriority();
            }
        });
        
        document.addEventListener('keydown', function(event) {
            if (event.key === 'Escape' && document.getElementById('detailModal').classList.contains('show')) {
                hideDetailModal();
            }
        });

        // Close modal when clicking outside
        window.onclick = function(event) {
            const createModal = document.getElementById('createModal');
            const detailModal = document.getElementById('detailModal');
            
            if (event.target == createModal) {
                hideCreateModal();
            } else if (event.target == detailModal) {
                hideDetailModal();
            }
        }
    </script>
</body>
</html>
"""


def generate_kanban_html(session: Session) -> str:
    """Generate kanban board HTML"""
    todos = session.exec(select(Todo)).all()

    # Group todos by status
    todos_by_status: dict[Status, list[Todo]] = {
        Status.OPEN: [],
        Status.IN_PROGRESS: [],
        Status.DONE: [],
        Status.CANCELLED: [],
    }

    for todo in todos:
        todos_by_status[todo.status].append(todo)

    # Generate kanban columns HTML
    status_config = {
        Status.OPEN: {"title": "To Do", "class": "open"},
        Status.IN_PROGRESS: {"title": "In Progress", "class": "in-progress"},
        Status.DONE: {"title": "Done", "class": "done"},
        Status.CANCELLED: {"title": "Cancelled", "class": "cancelled"},
    }

    kanban_html = ""
    for status, config in status_config.items():
        todo_cards = ""
        for todo in todos_by_status[status]:
            todo_id = html.escape(str(todo.id))
            priority = html.escape(todo.priority.value)
            tags_html = ""
            if todo.tags:
                tags = [tag.strip() for tag in todo.tags.split(",")]
                tag_elements = []
                for tag in tags[:5]:
                    tag_class = (
                        f"tag-{tag.lower()}"
                        if tag.lower()
                        in [
                            "backend",
                            "frontend",
                            "security",
                            "feature",
                            "bugfix",
                            "enhancement",
                            "testing",
                            "docs",
                            "api",
                            "ui",
                            "database",
                            "performance",
                            "refactor",
                        ]
                        else ""
                    )
                    tag_elements.append(f'<span class="tag {html.escape(tag_class)}">{html.escape(tag)}</span>')
                if len(tags) > 5:
                    tag_elements.append(f'<span class="tag">+{html.escape(str(len(tags) - 5))}</span>')
                tags_html = f'<div class="card-tags">{"".join(tag_elements)}</div>'

            due_date_html = ""
            if todo.due_date:
                due_date_html = f"""<div class="due-date">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"
                         aria-hidden="true" focusable="false">
                        <rect x="3" y="5" width="18" height="16" rx="2" />
                        <path d="M16 3v4M8 3v4M3 11h18" />
                    </svg>
                    <span>Due: {html.escape(str(todo.due_date))}</span>
                </div>"""

            todo_cards += f'''
            <div class="todo-card priority-{priority}" data-todo-id="{todo_id}"
                 tabindex="0" role="button"
                 aria-label="Open details for task #{todo_id}: {html.escape(todo.description)}"
                 onclick="showDetailModal({todo_id})" onkeydown="handleCardKeydown(event, {todo_id})"
                 style="cursor: pointer;">
                <div class="card-header">
                    <div class="card-title">{html.escape(todo.description)}</div>
                    <div class="card-id">#{todo_id}</div>
                </div>
                {tags_html}
                <div class="card-footer">
                    {due_date_html}
                    <div class="priority-indicator {priority}">
                        <span class="priority-dot {priority}" aria-hidden="true"></span>
                        <span>{html.escape(todo.priority.value.title())} Priority</span>
                    </div>
                </div>
                <div class="card-actions">
                    <button class="btn btn-secondary btn-sm" hx-delete="/todos/{todo_id}"
                            hx-target="#kanban-board" hx-swap="innerHTML"
                            hx-confirm="Delete this todo?">Delete</button>
                </div>
            </div>
            '''

        kanban_html += f'''
        <div class="kanban-column">
            <div class="column-header">
                <h2 class="column-title">{html.escape(config["title"])}</h2>
                <span class="item-count">{html.escape(str(len(todos_by_status[status])))}</span>
            </div>
            <div class="todo-list" data-status="{html.escape(status.value)}">
                {todo_cards}
            </div>
        </div>
        '''

    return kanban_html


@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request, session: Session = Depends(get_session)):
    """Main kanban board page"""
    kanban_html = generate_kanban_html(session)

    # Use Jinja2 to render template
    from jinja2 import Template

    template = Template(HTML_BASE)
    return template.render(kanban_content=kanban_html)


@app.get("/kanban-board", response_class=HTMLResponse)
async def get_kanban_board(session: Session = Depends(get_session)):
    """Get just the kanban board HTML for HTMX updates"""
    return generate_kanban_html(session)


@app.post("/todos")
async def create_todo(
    description: str = Form(...),
    priority: Priority = Form(Priority.MEDIUM),
    tags: Optional[str] = Form(None),
    due_date: Optional[str] = Form(None),
    long_description: Optional[str] = Form(None),
    session: Session = Depends(get_session),
):
    """Create a new todo"""
    description = description.strip()
    if not description:
        raise HTTPException(status_code=422, detail="Description cannot be empty.")

    due_date_obj = None
    if due_date:
        try:
            due_date_obj = datetime.strptime(due_date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=422, detail="Due date must be a valid date in YYYY-MM-DD format.") from None

    todo = Todo(
        description=description,
        long_description=long_description if long_description else None,
        priority=priority,
        tags=tags if tags else None,
        due_date=due_date_obj,
    )

    session.add(todo)
    session.commit()

    # Return redirect to main page after successful creation
    return RedirectResponse(url="/", status_code=303)


@app.put("/todos/{todo_id}/status")
async def update_todo_status(todo_id: int, status: Status = Form(...), session: Session = Depends(get_session)):
    """Update todo status (for drag and drop)"""
    todo = session.get(Todo, todo_id)
    if not todo:
        raise HTTPException(status_code=404, detail="Todo not found")

    todo.status = status
    todo.updated_at = utc_now()
    session.add(todo)
    session.commit()

    # Return just a success response - the frontend will handle the UI update
    from fastapi.responses import JSONResponse

    return JSONResponse({"success": True})


@app.delete("/todos/{todo_id}")
async def delete_todo(todo_id: int, session: Session = Depends(get_session)):
    """Delete a todo"""
    todo = session.get(Todo, todo_id)
    if not todo:
        raise HTTPException(status_code=404, detail="Todo not found")

    delete_todo_with_dependencies(session, todo)
    session.commit()

    # Return redirect to main page after successful deletion
    return RedirectResponse(url="/", status_code=303)


def todo_to_dict(todo: Todo) -> dict:
    return {
        "id": todo.id,
        "description": todo.description,
        "long_description": todo.long_description,
        "status": todo.status,
        "priority": todo.priority,
        "tags": todo.tags,
        "due_date": todo.due_date.isoformat() if todo.due_date else None,
        "created_at": todo.created_at.isoformat() if todo.created_at else None,
        "updated_at": todo.updated_at.isoformat() if todo.updated_at else None,
    }


def dependency_summary(todo: Todo) -> dict:
    return {"id": todo.id, "description": todo.description, "status": todo.status.value}


@app.get("/todos/{todo_id}/details")
async def get_todo_details(todo_id: int, session: Session = Depends(get_session)):
    """Get detailed information about a specific todo"""
    todo = session.get(Todo, todo_id)
    if not todo:
        raise HTTPException(status_code=404, detail="Todo not found")

    from fastapi.responses import JSONResponse

    details = todo_to_dict(todo)
    blocked_by_rows = cast(
        Sequence[Todo],
        session.exec(
            select(Todo)
            .join(TodoDependency, TodoDependency.blocker_id == Todo.id)  # type: ignore[arg-type]
            .where(TodoDependency.blocked_id == todo_id)
            .order_by(Todo.id)  # type: ignore[arg-type]
        ).all(),
    )
    blocks_rows = cast(
        Sequence[Todo],
        session.exec(
            select(Todo)
            .join(TodoDependency, TodoDependency.blocked_id == Todo.id)  # type: ignore[arg-type]
            .where(TodoDependency.blocker_id == todo_id)
            .order_by(Todo.id)  # type: ignore[arg-type]
        ).all(),
    )
    details["blocked_by"] = [dependency_summary(t) for t in blocked_by_rows]
    details["blocks"] = [dependency_summary(t) for t in blocks_rows]
    already_blocking = {t.id for t in blocked_by_rows}
    candidates = session.exec(select(Todo).order_by(Todo.id)).all()  # type: ignore[arg-type]
    details["blocker_candidates"] = [
        dependency_summary(t) for t in candidates if t.id != todo_id and t.id not in already_blocking
    ]

    return JSONResponse(details)


@app.post("/todos/{todo_id}/dependencies")
async def add_todo_dependency(todo_id: int, blocker_id: int = Form(...), session: Session = Depends(get_session)):
    """Make blocker_id block todo_id, using the validation shared with the MCP add_dependency tool."""
    try:
        check_new_dependency(session, blocker_id, todo_id)
    except DependencyRejected as rejection:
        status_code = 404 if rejection.kind == "not_found" else 422
        raise HTTPException(status_code=status_code, detail=rejection.message) from None

    session.add(TodoDependency(blocker_id=blocker_id, blocked_id=todo_id, created_at=utc_now()))
    session.commit()

    from fastapi.responses import JSONResponse

    return JSONResponse({"success": True, "blocker_id": blocker_id, "blocked_id": todo_id}, status_code=201)


@app.delete("/todos/{todo_id}/dependencies/{blocker_id}")
async def remove_todo_dependency(todo_id: int, blocker_id: int, session: Session = Depends(get_session)):
    """Remove the edge where blocker_id blocks todo_id."""
    dependency = session.exec(
        select(TodoDependency).where((TodoDependency.blocker_id == blocker_id) & (TodoDependency.blocked_id == todo_id))
    ).first()
    if not dependency:
        raise HTTPException(status_code=404, detail=f"No dependency found where #{blocker_id} blocks #{todo_id}")

    session.delete(dependency)
    session.commit()

    from fastapi.responses import JSONResponse

    return JSONResponse({"success": True})


@app.put("/todos/{todo_id}")
async def update_todo_fields(
    todo_id: int,
    description: str = Form(...),
    priority: Priority = Form(...),
    long_description: Optional[str] = Form(None),
    tags: Optional[str] = Form(None),
    due_date: Optional[str] = Form(None),
    session: Session = Depends(get_session),
):
    """Replace the editable fields of a todo; blank optional fields are cleared. Status is untouched."""
    todo = session.get(Todo, todo_id)
    if not todo:
        raise HTTPException(status_code=404, detail="Todo not found")

    description = description.strip()
    if not description:
        raise HTTPException(status_code=422, detail="Description cannot be empty.")

    due_date_obj = None
    if due_date and due_date.strip():
        try:
            due_date_obj = datetime.strptime(due_date.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=422, detail="Due date must be a valid date in YYYY-MM-DD format.") from None

    todo.description = description
    todo.priority = priority
    todo.long_description = long_description if long_description and long_description.strip() else None
    todo.tags = tags.strip() if tags and tags.strip() else None
    todo.due_date = due_date_obj
    todo.updated_at = utc_now()
    session.add(todo)
    session.commit()
    session.refresh(todo)

    from fastapi.responses import JSONResponse

    return JSONResponse(todo_to_dict(todo))


def setup_database(project_dir: Optional[str] = None):
    """Set up database connection"""
    global engine

    if project_dir:
        project_dir_path = pathlib.Path(project_dir).resolve()
        if not project_dir_path.is_dir():
            print(f"Error: Project directory does not exist: {project_dir_path}")
            sys.exit(1)
        database_file = project_dir_path / "todo.db"
    else:
        print("Warning: --project-dir not specified. Using current directory.")
        database_file = pathlib.Path.cwd() / "todo.db"

    database_url = f"sqlite:///{database_file.resolve()}"
    engine = create_engine(database_url)

    # Create tables
    SQLModel.metadata.create_all(engine)

    # Run migrations for existing databases
    run_migrations(engine)

    print(f"Database: {database_file}")
    return database_url


def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description="Todo Kanban Web Interface")
    parser.add_argument("--project-dir", type=str, help="Project directory containing todo.db")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host to bind to (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind to (default: 8000)")

    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="Extra hostname the board may be opened under, e.g. a LAN name or proxy domain (repeatable)",
    )

    args = parser.parse_args()
    allow_hostnames(args.host, args.allowed_host)

    # Setup database
    setup_database(args.project_dir)

    print(f"🚀 Starting Todo Kanban Board at http://{args.host}:{args.port}")
    print("   Press Ctrl+C to stop")

    # Run the server
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
