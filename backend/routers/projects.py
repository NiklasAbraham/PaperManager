from fastapi import APIRouter, HTTPException, status, Depends
from fastapi.responses import Response
from pydantic import BaseModel
from db.connection import get_driver
from db.queries.projects import (
    create_project, get_project, list_projects, update_project,
    delete_project, add_paper_to_project, remove_paper_from_project,
    get_project_papers, link_projects,
    add_project_member, remove_project_member, get_project_members, get_user_project_role, list_user_projects,
)
from db.queries.conversations import list_paper_conversations, get_messages
from models.schemas import (
    ProjectCreate, ProjectUpdate, ProjectOut, ProjectPaperLink,
    ProjectMemberAdd, ProjectMemberUpdate, ProjectMemberOut,
)
from services.auth import get_current_user

router = APIRouter(prefix="/projects", tags=["projects"])


def _bib_escape(s: str) -> str:
    return s.replace("{", "\\{").replace("}", "\\}").replace("&", "\\&")


class ProjectNoteBody(BaseModel):
    content: str


class ProjectKeywordsBody(BaseModel):
    content: str


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create(body: ProjectCreate):
    from services.auth import get_request_user

    driver = get_driver()
    project = create_project(driver, body.model_dump())
    # Only members see a project (db/queries/visibility.py), so the creator joins it;
    # without this a non-admin's new project vanished from their own list.
    user = get_request_user()
    if user:
        add_project_member(driver, project["id"], user, role="admin")
    return project


@router.get("")
def list_all():
    return list_projects(get_driver())


@router.get("/{project_id}")
def get_one(project_id: str):
    from db.queries.visibility import can_see_project

    driver = get_driver()
    project = get_project(driver, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if not can_see_project(driver, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    papers = [_list_row(p) for p in get_project_papers(driver, project_id)]
    return {**project, "papers": papers}


# Large per-paper fields the project list never shows (full text, vectors).
_HEAVY_FIELDS = ("raw_text", "embedding")


def _list_row(paper: dict) -> dict:
    """Trim a paper for the project list and add the fields its type filter uses."""
    row = {k: v for k, v in paper.items() if k not in _HEAVY_FIELDS}
    row["document_type"] = paper.get("document_type") or "paper"
    row["has_pdf"] = bool(paper.get("drive_file_id"))
    return row


@router.patch("/{project_id}", response_model=ProjectOut)
def update(project_id: str, body: ProjectUpdate):
    data = {k: v for k, v in body.model_dump().items() if v is not None}
    project = update_project(get_driver(), project_id, data)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(project_id: str):
    from db.queries.wiki import delete_wiki

    delete_wiki(get_driver(), project_id)
    if not delete_project(get_driver(), project_id):
        raise HTTPException(status_code=404, detail="Project not found")


@router.post("/{project_id}/papers", status_code=status.HTTP_201_CREATED)
def add_paper(project_id: str, body: ProjectPaperLink):
    if not get_project(get_driver(), project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    add_paper_to_project(get_driver(), body.paper_id, project_id)
    return {"project_id": project_id, "paper_id": body.paper_id}


@router.delete("/{project_id}/papers/{paper_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_paper(project_id: str, paper_id: str):
    remove_paper_from_project(get_driver(), paper_id, project_id)


@router.get("/{project_id}/tags")
def get_tags(project_id: str):
    """Return all tags across papers in this project, with counts and paper IDs."""
    driver = get_driver()
    with driver.session() as session:
        result = session.run(
            """
            MATCH (p:Paper)-[:IN_PROJECT]->(proj:Project {id: $pid})
            MATCH (p)-[:TAGGED]->(t:Tag)
            WITH t.name AS tag, collect(p.id) AS paper_ids
            RETURN tag, paper_ids, size(paper_ids) AS count
            ORDER BY count DESC, tag ASC
            """,
            pid=project_id,
        )
        return [
            {"name": r["tag"], "count": r["count"], "paper_ids": list(r["paper_ids"])}
            for r in result
        ]


@router.post("/{project_a_id}/related/{project_b_id}", status_code=status.HTTP_201_CREATED)
def relate(project_a_id: str, project_b_id: str):
    link_projects(get_driver(), project_a_id, project_b_id)
    return {"related": [project_a_id, project_b_id]}


# ── Project note ──────────────────────────────────────────────────────────────

@router.get("/{project_id}/note")
def get_note(project_id: str):
    driver = get_driver()
    with driver.session() as session:
        r = session.run(
            "MATCH (p:Project {id: $id}) RETURN p.note AS note", id=project_id
        ).single()
    if r is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"content": r["note"] or ""}


@router.put("/{project_id}/note")
def upsert_note(project_id: str, body: ProjectNoteBody):
    driver = get_driver()
    with driver.session() as session:
        r = session.run(
            "MATCH (p:Project {id: $id}) SET p.note = $note RETURN p.note AS note",
            id=project_id, note=body.content,
        ).single()
    if r is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"content": r["note"] or ""}


# ── Project keywords (for literature search) ──────────────────────────────────

@router.get("/{project_id}/keywords")
def get_keywords(project_id: str):
    driver = get_driver()
    with driver.session() as session:
        r = session.run(
            "MATCH (p:Project {id: $id}) RETURN p.keywords AS keywords", id=project_id
        ).single()
    if r is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"content": r["keywords"] or ""}


@router.put("/{project_id}/keywords")
def upsert_keywords(project_id: str, body: ProjectKeywordsBody):
    driver = get_driver()
    with driver.session() as session:
        r = session.run(
            "MATCH (p:Project {id: $id}) SET p.keywords = $kw RETURN p.keywords AS keywords",
            id=project_id, kw=body.content,
        ).single()
    if r is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"content": r["keywords"] or ""}


# ── Project exports ───────────────────────────────────────────────────────────

@router.get("/{project_id}/export/conversations")
def export_conversations(project_id: str):
    """Export all paper conversations in this project as a markdown file."""
    driver = get_driver()
    project = get_project(driver, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    papers = get_project_papers(driver, project_id)

    lines: list[str] = [f"# Conversations — {project['name']}\n"]

    for paper in papers:
        convs = list_paper_conversations(driver, paper["id"])
        if not convs:
            continue
        lines.append(f"\n## {paper.get('title', 'Untitled')}\n")
        for conv in convs:
            lines.append(f"\n### {conv.get('title', 'Conversation')}")
            if conv.get("compacted"):
                lines.append("*(compacted)*\n")
            msgs = get_messages(driver, conv["id"])
            for msg in msgs:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                if role == "system":
                    lines.append(f"\n> **Summary**\n>\n> {content.replace(chr(10), chr(10) + '> ')}\n")
                elif role == "user":
                    lines.append(f"\n**You:** {content}\n")
                else:
                    lines.append(f"\n**Assistant:** {content}\n")

    slug = project["name"].replace(" ", "_")[:40]
    return Response(
        "\n".join(lines),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={slug}_conversations.md"},
    )


@router.get("/{project_id}/export/bibtex")
def export_bibtex(project_id: str):
    driver = get_driver()
    project = get_project(driver, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    papers = get_project_papers(driver, project_id)

    # Fetch authors for each paper
    with driver.session() as session:
        result = session.run(
            """
            MATCH (p:Paper)-[:IN_PROJECT]->(proj:Project {id: $pid})
            OPTIONAL MATCH (p)-[:AUTHORED_BY]->(a:Person)
            WITH p, collect(a.name) AS authors
            RETURN p, authors ORDER BY p.title
            """,
            pid=project_id,
        )
        rows = [(dict(r["p"]), r["authors"]) for r in result]

    lines: list[str] = []
    for props, authors in rows:
        key = (props.get("id") or "unknown")[:8]
        lines.append(f"@article{{{key},")
        lines.append(f"  title  = {{{_bib_escape(props.get('title') or '')}}},")
        if authors:
            lines.append(f"  author = {{{' and '.join(authors)}}},")
        if props.get("year"):
            lines.append(f"  year   = {{{props['year']}}},")
        if props.get("doi"):
            lines.append(f"  doi    = {{{props['doi']}}},")
        if props.get("venue"):
            lines.append(f"  journal = {{{_bib_escape(props['venue'])}}},")
        lines.append("}")
        lines.append("")

    slug = project["name"].replace(" ", "_")[:40]
    return Response(
        "\n".join(lines),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={slug}.bib"},
    )


@router.get("/{project_id}/export/csv")
def export_csv(project_id: str):
    import csv, io
    driver = get_driver()
    project = get_project(driver, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    with driver.session() as session:
        result = session.run(
            """
            MATCH (p:Paper)-[:IN_PROJECT]->(proj:Project {id: $pid})
            OPTIONAL MATCH (p)-[:AUTHORED_BY]->(a:Person)
            OPTIONAL MATCH (p)-[:ABOUT]->(t:Topic)
            OPTIONAL MATCH (p)-[:TAGGED]->(tag:Tag)
            WITH p, collect(DISTINCT a.name) AS authors,
                 collect(DISTINCT t.name) AS topics,
                 collect(DISTINCT tag.name) AS tags
            RETURN p, authors, topics, tags ORDER BY p.title
            """,
            pid=project_id,
        )
        rows = [(dict(r["p"]), r["authors"], r["topics"], r["tags"]) for r in result]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["title", "authors", "year", "doi", "venue", "abstract", "topics", "tags", "citation_count", "metadata_source"])
    for props, authors, topics, tags in rows:
        writer.writerow([
            props.get("title", ""),
            "; ".join(authors),
            props.get("year", ""),
            props.get("doi", ""),
            props.get("venue", ""),
            (props.get("abstract") or "").replace("\n", " "),
            "; ".join(topics),
            "; ".join(tags),
            props.get("citation_count", ""),
            props.get("metadata_source", ""),
        ])

    slug = project["name"].replace(" ", "_")[:40]
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={slug}.csv"},
    )


# ── Project Membership ────────────────────────────────────────────────────────


@router.post("/{project_id}/members", response_model=ProjectMemberOut, status_code=status.HTTP_201_CREATED)
def add_member(project_id: str, body: ProjectMemberAdd, current_user: str = Depends(get_current_user)):
    """Add a user to a project with a specific role (read/write/admin)."""
    # Check if project exists
    if not get_project(get_driver(), project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Check if current user is admin of the project or is admin user
    from db.queries.users import is_user_admin
    user_role = get_user_project_role(get_driver(), project_id, current_user)
    is_admin_user = is_user_admin(get_driver(), current_user)
    
    if user_role != "admin" and not is_admin_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only project admins can add members"
        )
    
    member = add_project_member(get_driver(), project_id, body.username, body.role)
    
    # Log the action
    from db.queries.audit_log import log_action
    try:
        log_action(
            get_driver(),
            current_user,
            "add_member",
            "project",
            project_id,
            {"added_user": body.username, "role": body.role}
        )
    except Exception:
        pass  # Don't fail the request if logging fails
    
    return ProjectMemberOut(**member)


@router.get("/{project_id}/members", response_model=list[ProjectMemberOut])
def list_members(project_id: str, current_user: str = Depends(get_current_user)):
    """List all members of a project."""
    # Check if project exists
    if not get_project(get_driver(), project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    
    members = get_project_members(get_driver(), project_id)
    return [ProjectMemberOut(**m) for m in members]


@router.patch("/{project_id}/members/{username}", response_model=ProjectMemberOut)
def update_member_role(
    project_id: str,
    username: str,
    body: ProjectMemberUpdate,
    current_user: str = Depends(get_current_user)
):
    """Update a member's role in a project."""
    # Check if project exists
    if not get_project(get_driver(), project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Check if current user is admin of the project or is admin user
    from db.queries.users import is_user_admin
    user_role = get_user_project_role(get_driver(), project_id, current_user)
    is_admin_user = is_user_admin(get_driver(), current_user)
    
    if user_role != "admin" and not is_admin_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only project admins can update member roles"
        )
    
    member = add_project_member(get_driver(), project_id, username, body.role)
    return ProjectMemberOut(**member)


@router.delete("/{project_id}/members/{username}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(project_id: str, username: str, current_user: str = Depends(get_current_user)):
    """Remove a member from a project."""
    # Check if project exists
    if not get_project(get_driver(), project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    
    # Check if current user is admin of the project or is admin user
    from db.queries.users import is_user_admin
    user_role = get_user_project_role(get_driver(), project_id, current_user)
    is_admin_user = is_user_admin(get_driver(), current_user)
    
    if user_role != "admin" and not is_admin_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only project admins can remove members"
        )
    
    if not remove_project_member(get_driver(), project_id, username):
        raise HTTPException(status_code=404, detail="Member not found in project")
    
    # Log the action
    from db.queries.audit_log import log_action
    try:
        log_action(
            get_driver(),
            current_user,
            "remove_member",
            "project",
            project_id,
            {"removed_user": username}
        )
    except Exception:
        pass  # Don't fail the request if logging fails


@router.get("/my-projects", response_model=list[ProjectOut])
def get_my_projects(current_user: str = Depends(get_current_user)):
    """Get all projects the current user is a member of."""
    projects = list_user_projects(get_driver(), current_user)
    return [ProjectOut(**p) for p in projects]
