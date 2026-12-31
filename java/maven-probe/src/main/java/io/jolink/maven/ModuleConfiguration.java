package io.jolink.maven;

import java.io.File;
import java.util.*;
import org.apache.maven.execution.MavenSession;
import org.apache.maven.plugin.BuildPluginManager;
import org.apache.maven.plugin.MojoExecution;
import org.apache.maven.project.MavenProject;
import org.codehaus.plexus.util.xml.Xpp3Dom;

/** Native compiler-plugin descriptor parsing and binary path classification. */
final class ModuleConfiguration {
    static void append(StringBuilder out, MavenSession session, MavenProject project,
            CompilerExecutions executions, BuildPluginManager plugins) throws Exception {
        File main = mainDescriptor(project, executions.main);
        boolean tests = Boolean.parseBoolean(project.getProperties().getProperty("jolink.probe.testSourcesRequired", "true"));
        List<String> testRoots = executions.test.passes.isEmpty() ? project.getTestCompileSourceRoots() : executions.test.passes.get(0).roots;
        File test = tests ? selectedDescriptor(testRoots, executions.test.configuration, "testIncludes", "testExcludes") : null;
        out.append(",\"jpms\":{");
        executions.main.moduleName = scope(out, "main", session, project, executions.main, plugins, main, null, project.getCompileClasspathElements());
        out.append(',');
        boolean useModules = tests && !"false".equalsIgnoreCase(value(executions.test.configuration, "useModulePath"));
        executions.test.moduleName = scope(out, "test", session, project, executions.test, plugins, useModules ? test : null,
                useModules && test == null ? main : null, project.getTestClasspathElements());
        out.append('}');
    }

    private static File mainDescriptor(MavenProject project, CompilerExecutions.Scope scope) throws Exception {
        List<String> roots = scope.passes.isEmpty() ? project.getCompileSourceRoots() : scope.passes.get(0).roots;
        return selectedDescriptor(roots, scope.configuration, "includes", "excludes");
    }

    static void appendPass(StringBuilder out, MavenSession session, MavenProject project, BuildPluginManager plugins,
            CompilerExecutions executions, CompilerExecutions.Scope scope, CompilerExecutions.Pass pass,
            List<String> classpath) throws Exception {
        boolean test = scope == executions.test;
        boolean enabled = !test || (Boolean.parseBoolean(project.getProperties().getProperty("jolink.probe.testSourcesRequired", "true"))
                && !"false".equalsIgnoreCase(value(pass.configuration, "useModulePath")));
        File descriptor = enabled ? selectedDescriptor(pass.roots, pass.configuration,
                test ? "testIncludes" : "includes", test ? "testExcludes" : "excludes") : null;
        File patch = test && enabled && descriptor == null ? mainDescriptor(project, executions.main) : null;
        out.append(',');
        scope(out, "jpms", session, project, scope, plugins, descriptor, patch, classpath);
    }

    @SuppressWarnings("unchecked")
    private static String scope(StringBuilder out, String label, MavenSession session, MavenProject project,
            CompilerExecutions.Scope scope, BuildPluginManager plugins, File descriptor, File patch,
            List<String> classpath) throws Exception {
        out.append('"').append(label).append("\":{");
        File active = descriptor == null ? patch : descriptor;
        String name = null;
        List<String> modulepath = new ArrayList<>();
        Set<String> reads = new LinkedHashSet<>();
        Set<String> qualified = new LinkedHashSet<>();
        Set<String> resolved = new LinkedHashSet<>();
        if (active != null && scope.execution != null) {
            ClassLoader loader = plugins.getPluginRealm(session, scope.execution.getMojoDescriptor().getPluginDescriptor());
            Class<?> managerType = loader.loadClass("org.codehaus.plexus.languages.java.jpms.LocationManager");
            Class<?> requestType = loader.loadClass("org.codehaus.plexus.languages.java.jpms.ResolvePathsRequest");
            Object manager = managerType.getConstructor().newInstance();
            Object mainDescriptor = parsed(manager, active);
            name = (String) mainDescriptor.getClass().getMethod("name").invoke(mainDescriptor);
            Map<String, File> projectOutputs = new LinkedHashMap<>();
            Map<String, Object> projectDescriptors = new LinkedHashMap<>();
            Set<String> allOutputs = new HashSet<>();
            Set<String> classpathKeys = new HashSet<>();
            for (String path : classpath) classpathKeys.add(new File(path).getCanonicalPath());
            for (MavenProject reactor : session.getProjects()) {
                File output = new File(reactor.getBuild().getOutputDirectory()).getCanonicalFile();
                allOutputs.add(output.getPath());
                File source = descriptor(reactor.getCompileSourceRoots());
                if (source != null && classpathKeys.contains(output.getPath())) {
                    Object info = parsed(manager, source);
                    String module = (String) info.getClass().getMethod("name").invoke(info);
                    projectOutputs.put(module, output);
                    projectDescriptors.put(module, info);
                }
            }
            // Clean reactor outputs do not yet contain module-info.class. Walk
            // native-parsed source requires and let Plexus resolve binary graphs.
            Set<String> required = new LinkedHashSet<>();
            Deque<String> pending = new ArrayDeque<>();
            pending.add(name);
            projectDescriptors.put(name, mainDescriptor);
            while (!pending.isEmpty()) {
                String module = pending.removeFirst();
                if (!required.add(module)) continue;
                Object info = projectDescriptors.get(module);
                if (info != null) for (Object requires : (Set<?>) info.getClass().getMethod("requires").invoke(info)) {
                    pending.add((String) requires.getClass().getMethod("name").invoke(requires));
                }
            }
            List<File> binaries = new ArrayList<>();
            for (String path : classpath) if (!allOutputs.contains(new File(path).getCanonicalPath())) binaries.add(new File(path));
            Object request = requestType.getMethod("ofFiles", Collection.class).invoke(null, binaries);
            requestType.getMethod("setMainModuleDescriptor", Object.class).invoke(request, active);
            requestType.getMethod("setIncludeStatic", boolean.class).invoke(request, true);
            requestType.getMethod("setAdditionalModules", Collection.class).invoke(request, required);
            Object result = managerType.getMethod("resolvePaths", requestType).invoke(manager, request);
            Set<File> selected = ((Map<File, ?>) result.getClass().getMethod("getModulepathElements").invoke(result)).keySet();
            Set<String> selectedPaths = new HashSet<>();
            for (File file : selected) selectedPaths.add(file.getCanonicalPath());
            for (String module : required) if (projectOutputs.containsKey(module)) selectedPaths.add(projectOutputs.get(module).getPath());
            for (String path : classpath) if (selectedPaths.contains(new File(path).getCanonicalPath())) modulepath.add(new File(path).getCanonicalPath());
            if (patch != null) {
                // javac's ALL-UNNAMED test patch can also read modules already
                // resolved through indirect requires. JDT needs explicit edges.
                // Do not widen production reads or export internal packages.
                reads.add(name + "=ALL-UNNAMED");
                Map<File, ?> descriptors = (Map<File, ?>) result.getClass().getMethod("getPathElements").invoke(result);
                for (File entry : selected)
                    addModule(descriptors.get(entry), resolved, qualified);
                for (String module : required)
                    addModule(projectDescriptors.get(module), resolved, qualified);
                resolved.remove(name);
                for (String module : resolved) reads.add(name + "=" + module);
            }
        }
        ExportBuildWorldMojo.field(out, "moduleName", descriptor == null ? null : name, false);
        ExportBuildWorldMojo.field(out, "moduleDescriptor", descriptor == null ? null : descriptor.getCanonicalPath(), true);
        ExportBuildWorldMojo.field(out, "patchModule", patch == null ? null : name, true);
        ExportBuildWorldMojo.stringList(out, "modulePath", modulepath, true);
        if (patch != null) {
            ExportBuildWorldMojo.stringList(out, "resolvedModules", new ArrayList<>(resolved), true);
            ExportBuildWorldMojo.stringList(out, "qualifiedExports", new ArrayList<>(qualified), true);
        }
        ExportBuildWorldMojo.stringList(out, "addReads", new ArrayList<>(reads), true);
        out.append('}');
        return descriptor == null ? null : name;
    }

    private static void addModule(Object info, Set<String> resolved, Set<String> qualified) throws Exception {
        if (info == null) return;
        String module = (String) info.getClass().getMethod("name").invoke(info);
        if (!resolved.add(module)) return;
        for (Object export : (Set<?>) info.getClass().getMethod("exports").invoke(info)) {
            Set<?> targets = (Set<?>) export.getClass().getMethod("targets").invoke(export);
            if (targets != null && !targets.isEmpty())
                qualified.add(module + "/" + export.getClass().getMethod("source").invoke(export));
        }
    }

    private static Object parsed(Object manager, File descriptor) throws Exception {
        Object parsed = manager.getClass().getMethod("parseModuleDescriptor", File.class).invoke(manager, descriptor);
        return parsed.getClass().getMethod("getModuleDescriptor").invoke(parsed);
    }

    static File descriptor(List<String> roots) throws Exception {
        for (String root : roots) {
            File file = new File(root, "module-info.java");
            if (file.isFile()) return file.getCanonicalFile();
        }
        return null;
    }

    private static File selectedDescriptor(List<String> roots, Xpp3Dom configuration, String includes, String excludes) throws Exception {
        Xpp3Dom included = configuration.getChild(includes), excluded = configuration.getChild(excludes);
        boolean selected = included == null || included.getChildCount() == 0;
        if (included != null) for (Xpp3Dom pattern : included.getChildren())
            selected |= MavenPlexus.matches(pattern.getValue(), "module-info.java");
        if (excluded != null) for (Xpp3Dom pattern : excluded.getChildren())
            if (MavenPlexus.matches(pattern.getValue(), "module-info.java")) selected = false;
        return selected ? descriptor(roots) : null;
    }

    private static String value(Xpp3Dom configuration, String name) {
        Xpp3Dom child = configuration.getChild(name);
        return child == null || child.getValue() == null ? "" : child.getValue().trim();
    }
}
