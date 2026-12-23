"""How a series' twin Y column (#402) is styled."""
import dataclasses


def twin_y_style(style):
    """The series' style recolored for its twin Y trace: `twin_y_color`
    replaces the line color and any explicit marker colors (blank marker
    colors keep inheriting), and the area fill is dropped."""
    color = style.twin_y_color
    marker = style.marker
    twin_marker = dataclasses.replace(
        marker,
        marker_color=color if marker.marker_color else "",
        marker_edge_color=color if marker.marker_edge_color else "",
    )
    return dataclasses.replace(style, color=color, marker=twin_marker, fill_enabled=False)
