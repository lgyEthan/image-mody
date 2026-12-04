"""CPU work runs in a child process so native codecs cannot block Qt's event loop."""

from __future__ import annotations

from .language import tr


def run_job(
    connection,
    kind,
    assets,
    settings,
    cancel,
    folder=None,
    merge_name=None,
    sample=None,
    cache_path=None,
    cached=None,
    print_only=False,
    destination=None,
    stems=None,
    workflow=False,
    applied=False,
    page=0,
    output_pages=1,
):
    from dataclasses import replace

    from .imaging import preview_encoded, preview_source, sample_estimate
    from .models import Cancelled, TrialCache, check_cancel, source_fingerprints
    from .service import (
        measure,
        measure_merged,
        render_print,
        save_asset,
        save_merged,
        save_print_layout,
        save_working,
    )

    try:
        if kind == "preview":
            asset = assets[0]
            pdf = asset.path if asset.is_pdf else None
            if asset.print_layout:
                result = render_print(asset, asset.print_layout, cancel)
                connection.send(("preview", preview_encoded(result, edge=900), b""))
                pdf = result.data if result.extension == ".pdf" else None
            else:
                connection.send(("preview", *preview_source(asset, edge=1600)))
            if pdf is not None:
                from .pdf import raster_report

                try:
                    rows, notes = raster_report(pdf, cancel)
                except Cancelled:
                    raise
                except Exception:
                    rows, notes = [], [tr("이 PDF의 이미지 배치를 모두 읽을 수 없습니다.")]
                connection.send(("pdf-dpi", rows, notes))
        elif kind == "canvas-page":
            from .imaging import preview_file

            asset = assets[0]
            original = preview_file(asset.path, page=page) if page < asset.frames else b""
            result = (
                preview_file(cache_path, page=page, pdf=bool(settings))
                if cache_path is not None and page < output_pages
                else b""
            )
            connection.send(("canvas-page", original, result))
        elif kind == "print-preview":
            from .imaging import thumbnail
            from .pdf import render_preview

            asset = assets[0]
            data = (
                render_preview(asset.path, 1000, settings)
                if asset.is_pdf
                else thumbnail(asset, 1000)
            )
            connection.send(("print", data))
        elif kind == "sample":
            connection.send(("sample", *sample_estimate(assets[0], settings, sample, cancel)))
        elif kind in {"estimate", "estimate_merge"}:
            if kind == "estimate":
                assets = [replace(assets[0], compression=None)]
            fingerprints = source_fingerprints(assets)
            if kind == "estimate_merge":
                result = measure_merged(assets, settings, cancel)
            elif applied and settings.mode == "original" and assets[0].print_layout:
                asset = assets[0]
                result = render_print(asset, asset.print_layout, cancel)
                result.pages = asset.frames if asset.is_pdf else 1
            else:
                result = measure(assets[0], settings, cancel)
            check_cancel(cancel)
            preview = preview_encoded(result, edge=1600 if applied else 1000)
            if result.extension == ".pdf":
                from .pdf import raster_report

                try:
                    result.image_report = raster_report(result.data, cancel)
                except Cancelled:
                    raise
                except Exception:
                    result.image_report = [], [tr("이 PDF의 이미지 배치를 모두 읽을 수 없습니다.")]
            # Transfer metrics and a thumbnail, not a second copy of a large output.
            size = result.size_bytes
            trial = None
            if (
                cache_path is not None
                and (result.target_met or applied)
                and fingerprints == source_fingerprints(assets)
            ):
                cache_path.write_bytes(result.data)
                trial = TrialCache(
                    cache_path, settings, fingerprints, kind == "estimate_merge", result, size
                )
            result.data = b""
            connection.send(("estimate", result, size, preview, trial))
        elif kind == "export":
            results, errors, cancelled = [], [], False

            def saved(result):
                results.append(result)
                connection.send(("saved", result))

            def progress(index, total, name):
                connection.send(("progress", index, total, name))

            try:
                if merge_name is not None:
                    saved(
                        save_merged(
                            assets,
                            settings,
                            folder,
                            merge_name,
                            cancel,
                            progress,
                            cached=cached,
                            destination=destination,
                        )
                    )
                else:
                    for index, asset in enumerate(assets):
                        check_cancel(cancel)
                        progress(index, len(assets), asset.path.name)
                        try:
                            if workflow:
                                save_working(
                                    asset, folder, cancel, saved, cached,
                                    destination=destination, stem=stems[index] if stems else None,
                                )
                            elif print_only:
                                saved(
                                    save_print_layout(
                                        asset, asset.print_layout, folder, cancel, destination
                                    )
                                )
                            else:
                                save_asset(
                                    asset,
                                    settings,
                                    folder,
                                    cancel,
                                    saved,
                                    cached=cached,
                                    destination=destination,
                                    stem=stems[index] if stems else None,
                                )
                        except Cancelled:
                            raise
                        except Exception as exc:
                            errors.append(f"{asset.path.name}: {exc}")
                            connection.send(("error", errors[-1]))
            except Cancelled:
                cancelled = True
            except Exception as exc:
                errors.append(str(exc))
                connection.send(("error", errors[-1]))
            connection.send(("completed", results, errors, cancelled))
    except Cancelled:
        pass
    except Exception as exc:
        connection.send(("error", str(exc)))
    finally:
        # Windows Pipe.poll() can raise ERROR_BROKEN_PIPE once the sender
        # closes. End the protocol explicitly before closing its handle.
        connection.send(("done",))
        connection.close()
