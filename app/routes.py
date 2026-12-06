from flask import Blueprint, render_template

from .services.cards_service import (
    get_article_items,
    get_music_items,
    get_photo_items,
    get_random_home_cards,
)

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    cards = get_random_home_cards(limit=6)
    return render_template("index.html", cards=cards)


@bp.route("/musica")
def musica():
    items = get_music_items()
    return render_template("music.html", items=items)


@bp.route("/articoli")
def articoli():
    items = get_article_items()
    return render_template("articles.html", items=items)


@bp.route("/foto")
def foto():
    items = get_photo_items()
    return render_template("photos.html", items=items)