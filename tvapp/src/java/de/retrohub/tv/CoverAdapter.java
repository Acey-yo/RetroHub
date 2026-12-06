package de.retrohub.tv;

import android.graphics.Bitmap;
import android.graphics.drawable.GradientDrawable;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewOutlineProvider;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.Interpolator;
import android.widget.ImageView;
import android.widget.TextView;

import androidx.recyclerview.widget.RecyclerView;

import com.limelight.R;

import java.util.Collections;
import java.util.List;

/** Große Cover-Kacheln im Raster. */
final class CoverAdapter extends RecyclerView.Adapter<CoverAdapter.Holder> {
    interface Host {
        void onGameFocused(int position, Game game);

        void onGameClicked(int position, Game game);

        SystemInfo systemOf(Game game);

        boolean isRunning(Game game);
    }

    private static final Interpolator EASE = new DecelerateInterpolator(1.6f);
    static final float FOCUS_SCALE = 1.1f;

    private final Host host;
    private final ImageLoader images;
    private final int tileWidth;
    private final int tileHeight;
    private final int coverRequestWidth;
    private final float radius;
    private final float lift;
    private List<Game> items = Collections.emptyList();

    CoverAdapter(Host host, ImageLoader images, int tileWidth, int tileHeight, float radius, float lift) {
        this.host = host;
        this.images = images;
        this.tileWidth = tileWidth;
        this.tileHeight = tileHeight;
        this.radius = radius;
        this.lift = lift;
        // passende Vorschaugröße vom Server (Stufen siehe covers.py), etwas größer wegen der Fokus-Vergrößerung
        int want = Math.round(tileWidth * FOCUS_SCALE);
        this.coverRequestWidth = want <= 240 ? 240 : want <= 320 ? 320 : want <= 400 ? 400 : 480;
        setHasStableIds(true);
    }

    void setItems(List<Game> list) {
        items = list;
        notifyDataSetChanged();
    }

    Game get(int position) {
        return position >= 0 && position < items.size() ? items.get(position) : null;
    }

    int indexOf(Game g) {
        return g == null ? -1 : items.indexOf(g);
    }

    String coverUrl(Game g) {
        return g.hasCover() ? Api.coverUrl(g, coverRequestWidth) : null;
    }

    void prefetch(int from, int to) {
        for (int i = Math.max(0, from); i < Math.min(items.size(), to); i++) {
            Game g = items.get(i);
            if (g.hasCover()) {
                images.prefetch(coverUrl(g), coverRequestWidth, true);
            }
        }
    }

    @Override
    public int getItemCount() {
        return items.size();
    }

    @Override
    public long getItemId(int position) {
        return items.get(position).stableId;
    }

    @Override
    public Holder onCreateViewHolder(ViewGroup parent, int viewType) {
        View v = LayoutInflater.from(parent.getContext()).inflate(R.layout.rh_tile, parent, false);
        ViewGroup.LayoutParams lp = v.getLayoutParams();
        lp.width = tileWidth;
        lp.height = tileHeight;
        v.setLayoutParams(lp);
        v.setOutlineProvider(ViewOutlineProvider.BACKGROUND);
        v.setClipToOutline(true);
        return new Holder(v);
    }

    @Override
    public void onBindViewHolder(Holder h, int position) {
        Game g = items.get(position);
        h.game = g;
        SystemInfo sys = host.systemOf(g);
        boolean focused = h.itemView.isFocused();
        h.itemView.setScaleX(focused ? FOCUS_SCALE : 1f);
        h.itemView.setScaleY(focused ? FOCUS_SCALE : 1f);
        h.itemView.setTranslationZ(focused ? lift : 0f);
        h.itemView.setContentDescription(g.title);

        // Platzhalter in den Konsolenfarben, bis (oder falls nie) ein Cover kommt
        h.placeholder.setColors(new int[]{sys != null ? sys.color : 0xFF3A3D4A, sys != null ? sys.colorDark : 0xFF15161C});
        h.itemView.setBackground(h.placeholder);
        h.label.setText(g.title);
        h.label.setVisibility(View.VISIBLE);
        h.sys.setText(sys != null ? sys.shortName : "");
        h.sys.setVisibility(View.VISIBLE);
        h.cover.setImageDrawable(null);
        h.glow.setImageDrawable(null);
        h.fav.setVisibility(g.favorite ? View.VISIBLE : View.GONE);
        h.running.setVisibility(host.isRunning(g) ? View.VISIBLE : View.GONE);

        final Holder holder = h;
        images.load(h.cover, coverUrl(g), coverRequestWidth, true, new ImageLoader.Callback() {
            @Override
            public void onLoaded(ImageLoader.Entry e, boolean immediate) {
                holder.showCover(e, immediate);
            }
        });
    }

    @Override
    public void onViewRecycled(Holder h) {
        ImageLoader.cancel(h.cover);
        h.cover.setImageDrawable(null);
        h.glow.setImageDrawable(null);
        h.itemView.animate().cancel();
        h.game = null;
    }

    final class Holder extends RecyclerView.ViewHolder {
        final ImageView cover;
        final ImageView glow;
        final TextView label;
        final TextView sys;
        final ImageView fav;
        final TextView running;
        final GradientDrawable placeholder;
        Game game;

        Holder(View v) {
            super(v);
            cover = v.findViewById(R.id.rh_tile_cover);
            glow = v.findViewById(R.id.rh_tile_glow);
            label = v.findViewById(R.id.rh_tile_label);
            sys = v.findViewById(R.id.rh_tile_sys);
            fav = v.findViewById(R.id.rh_tile_fav);
            running = v.findViewById(R.id.rh_tile_running);
            label.setTypeface(Fonts.display());
            sys.setTypeface(Fonts.bold());
            running.setTypeface(Fonts.bold());
            glow.setColorFilter(0x8C000000, android.graphics.PorterDuff.Mode.SRC_ATOP);
            placeholder = new GradientDrawable(GradientDrawable.Orientation.TL_BR, new int[]{0xFF3A3D4A, 0xFF15161C});
            placeholder.setCornerRadius(radius);

            v.setOnFocusChangeListener(new View.OnFocusChangeListener() {
                @Override
                public void onFocusChange(View view, boolean hasFocus) {
                    view.animate()
                            .scaleX(hasFocus ? FOCUS_SCALE : 1f)
                            .scaleY(hasFocus ? FOCUS_SCALE : 1f)
                            .translationZ(hasFocus ? lift : 0f)
                            .setDuration(hasFocus ? 170 : 130)
                            .setInterpolator(EASE)
                            .start();
                    int pos = getAdapterPosition();
                    if (hasFocus && pos != RecyclerView.NO_POSITION && game != null) {
                        host.onGameFocused(pos, game);
                    }
                }
            });
            v.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View view) {
                    int pos = getAdapterPosition();
                    if (pos != RecyclerView.NO_POSITION && game != null) {
                        host.onGameClicked(pos, game);
                    }
                }
            });
        }

        void showCover(ImageLoader.Entry e, boolean immediate) {
            Bitmap tiny = e.tiny;
            if (tiny != null) {
                glow.setImageBitmap(tiny);
            }
            // Farbe statt Verlauf, aber dieselbe Form – die abgerundete Kontur bleibt erhalten
            placeholder.setColor(e.color);
            cover.setImageBitmap(e.bitmap);
            label.setVisibility(View.INVISIBLE);
            sys.setVisibility(View.INVISIBLE);
            if (!immediate) {
                cover.setAlpha(0f);
                glow.setAlpha(0f);
                cover.animate().alpha(1f).setDuration(160).start();
                glow.animate().alpha(1f).setDuration(160).start();
            } else {
                cover.setAlpha(1f);
                glow.setAlpha(1f);
            }
        }
    }
}
