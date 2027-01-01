package io.jolink.maven;

import java.io.File;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.InputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.nio.file.attribute.FileTime;
import java.security.MessageDigest;
import java.util.*;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.apache.maven.execution.MavenSession;
import org.apache.maven.plugin.BuildPluginManager;
import org.apache.maven.plugin.MojoExecution;
import org.apache.maven.plugin.PluginParameterExpressionEvaluator;
import org.apache.maven.model.Resource;
import org.apache.maven.project.MavenProject;
import org.codehaus.plexus.util.xml.Xpp3Dom;

/** Let Maven filter/copy resources; keep their outputs separate from old javac classes. */
final class ResourcePreparation implements AutoCloseable {
    static final String MAIN = "jolink.resources.main";
    static final String TEST = "jolink.resources.test";
    static final String INPUTS = "jolink.resources.inputs";
    static final String BINARIES = "jolink.precompiled";
    private final Map<Path, Output> outputs = new LinkedHashMap<>();
    private final Map<Path, Map<Path, FileTime>> observed = new LinkedHashMap<>();
    private final List<Resource> resourceSets = new ArrayList<>();
    private final List<Path> compilerScratch = new ArrayList<>();
    private Output pending;
    private String consumer = "";
    void addSelection(Resource selection) { resourceSets.add(selection); }

    void compilerSources(MavenProject project, MojoExecution execution,
                         PluginParameterExpressionEvaluator evaluator) throws Exception {
        Xpp3Dom config = execution.getConfiguration();
        List<String> includes = patterns(config.getChild("includes"), evaluator);
        List<String> excludes = patterns(config.getChild("excludes"), evaluator);
        for (String root : CompilerExecutions.sourceRoots(execution, evaluator, project.getCompileSourceRoots())) {
            Resource selection = new Resource();
            selection.setDirectory(root);
            selection.setIncludes(includes.isEmpty() ? Collections.singletonList("**/*.java") : includes);
            selection.setExcludes(excludes);
            addSelection(selection);
        }
    }
    void separateConsumerOutputs() {
        consumer = "\n" + System.getProperty("jolink.probe.scope", "test");
    }

    static boolean handles(MojoExecution execution) {
        return "org.apache.maven.plugins".equals(execution.getGroupId())
            && "maven-resources-plugin".equals(execution.getArtifactId())
            && Arrays.asList("resources", "testResources", "copy-resources").contains(execution.getGoal());
    }

    void execute(MavenSession session, MavenProject project, MojoExecution execution,
            BuildPluginManager plugins) throws Exception {
        execute(session, project, execution, plugins, true);
    }

    void execute(MavenSession session, MavenProject project, MojoExecution execution,
            BuildPluginManager plugins, boolean observeInputs) throws Exception {
        Xpp3Dom original = execution.getConfiguration();
        Xpp3Dom configured = new Xpp3Dom(original);
        Xpp3Dom output = configured.getChild("outputDirectory");
        PluginParameterExpressionEvaluator evaluator = new PluginParameterExpressionEvaluator(session, execution);
        Object resolved = MojoParameters.value(output, evaluator);
        Path destination = evaluator.alignToBaseDirectory(resolved instanceof File ? (File) resolved
            : new File(String.valueOf(resolved))).getCanonicalFile().toPath();
        Path owner = destination;
        for (String outputRoot : Arrays.asList(project.getBuild().getOutputDirectory(), project.getBuild().getTestOutputDirectory())) {
            Path path = new File(outputRoot).getCanonicalFile().toPath();
            if (destination.startsWith(path)) { owner=path; break; }
        }
        Output prepared = output(owner, project);
        if (pending != null && (pending != prepared || !observeInputs || readsOutput(original, evaluator, owner)))
            publishPending();
        output.setValue(prepared.staging.resolve(owner.relativize(destination)).toString());
        try {
            execution.setConfiguration(configured);
            plugins.executeMojo(session, execution);
            if (observeInputs) collectInputs(original, evaluator, execution);
            // Consecutive resource goals share staging. Publish the final
            // bytes once, before the next goal that can read Maven's output.
            pending = prepared;
            if (!observeInputs) publishPending();
        } finally {
            execution.setConfiguration(original);
        }
    }

    void publishPending() throws Exception {
        if (pending == null) return;
        pending.publish(Publisher.RESOURCES);
        pending = null;
    }

    private static boolean readsOutput(Xpp3Dom config, PluginParameterExpressionEvaluator evaluator,
                                       Path output) throws Exception {
        Xpp3Dom resources = config.getChild("resources");
        if (resources == null || resources.getChildCount() == 0) return true;
        for (Xpp3Dom resource : resources.getChildren()) {
            Path path = compilerPath(resource.getChild("directory"), evaluator);
            if (path == null || path.startsWith(output) || output.startsWith(path)
                    || Boolean.parseBoolean(String.valueOf(value(resource.getChild("filtering"), evaluator))))
                return true;
        }
        return false;
    }

    private static Path compilerPath(Xpp3Dom child, PluginParameterExpressionEvaluator evaluator) throws Exception {
        Object value = MojoParameters.value(child, evaluator);
        if (!(value instanceof File || value instanceof String)) return null;
        String text = value.toString();
        if (text.isEmpty() || text.contains("*") || text.contains("?")) return null;
        return evaluator.alignToBaseDirectory(new File(text)).getCanonicalFile().toPath();
    }

    // A compiler's incremental ledger must describe the selected output tree.
    static void redirectCompilerCache(Xpp3Dom config, PluginParameterExpressionEvaluator evaluator,
            MavenProject project, Path scratch) throws Exception {
        if (config == null) return;
        Path build = new File(project.getBuild().getDirectory()).getCanonicalFile().toPath();
        for (Xpp3Dom child : config.getChildren()) {
            if (!child.getName().toLowerCase(Locale.ROOT).contains("cache")) continue;
            Path path = compilerPath(child, evaluator);
            if (path != null && !path.equals(build) && path.startsWith(build))
                child.setValue(scratch.resolve(build.relativize(path)).toString());
        }
    }

    // A preceding compiler can share CLASS_OUTPUT with javac. Give it an empty
    // destination, so the classpath never picks up a previous javac invocation.
    boolean compile(MavenSession session, MavenProject project, MojoExecution execution,
                    BuildPluginManager plugins) throws Exception {
        Xpp3Dom original = execution.getConfiguration();
        if (original == null) return false;
        Xpp3Dom configured = new Xpp3Dom(original);
        Path owner = new File(project.getBuild().getOutputDirectory()).getCanonicalFile().toPath();
        PluginParameterExpressionEvaluator evaluator = new PluginParameterExpressionEvaluator(session, execution);
        Output prepared = null;
        for (Xpp3Dom child : configured.getChildren()) {
            if (!child.getName().toLowerCase(Locale.ROOT).contains("output")) continue;
            if (!owner.equals(compilerPath(child, evaluator))) continue;
            prepared = output(owner, project);
            child.setValue(prepared.staging.toString());
        }
        if (prepared == null) return false;
        Path scratch = Files.createTempDirectory(prepared.directory.getParent(), "compiler-");
        compilerScratch.add(scratch);
        redirectCompilerCache(configured, evaluator, project, scratch);
        try {
            execution.setConfiguration(configured);
            plugins.executeMojo(session, execution);
            prepared.publish(Publisher.COMPILER);
        } finally {
            execution.setConfiguration(original);
        }
        return true;
    }

    private Output output(Path owner, MavenProject project) throws Exception {
        Output prepared = outputs.get(owner);
        if (prepared == null) {
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(
                (project.getBasedir().getCanonicalPath() + "\n" + owner + consumer).getBytes(StandardCharsets.UTF_8));
            StringBuilder key = new StringBuilder();
            for (byte b : hash) key.append(String.format("%02x", b & 255));
            Path root = Paths.get(System.getProperty("jolink.probe.resourceCache",
                System.getProperty("user.home") + "/.cache/jolink-runtime/maven-resources"));
            prepared = new Output(owner, root.resolve(key.toString()));
            outputs.put(owner, prepared);
        }
        return prepared;
    }

    // A Mojo can write directly into the normal output tree. Take one
    // metadata baseline per scope, not one scan per execution or source edit.
    void observeOutputs(MavenProject project, boolean tests) throws Exception {
        if (!observed.isEmpty()) return;
        Path build = new File(project.getBuild().getDirectory()).getCanonicalFile().toPath();
        for (String directory : Arrays.asList(project.getBuild().getOutputDirectory(),
                tests ? project.getBuild().getTestOutputDirectory() : null)) {
            if (directory == null) continue;
            Path root = new File(directory).getCanonicalFile().toPath();
            if (!root.equals(build) && root.startsWith(build)) observed.put(root, resourceTimes(root));
        }
    }

    private static Map<Path, FileTime> resourceTimes(Path root) throws IOException {
        Map<Path, FileTime> times = new HashMap<>();
        if (Files.isDirectory(root)) {
            Files.walkFileTree(root, new SimpleFileVisitor<Path>() {
                public FileVisitResult visitFile(Path file, java.nio.file.attribute.BasicFileAttributes attrs) {
                    if (attrs.isRegularFile() && !file.toString().endsWith(".class"))
                        times.put(file, attrs.lastModifiedTime());
                    return FileVisitResult.CONTINUE;
                }
            });
        }
        return times;
    }

    void finish(MavenProject project, Set<String> inputs, Set<String> namedOutputs) throws Exception {
        publishPending();
        for (Path root : observed.keySet()) {
            Map<Path, FileTime> before = observed.get(root);
            for (Map.Entry<Path, FileTime> entry : resourceTimes(root).entrySet()) {
                Path file = entry.getKey();
                Path relative = root.relativize(file);
                // Incremental Mojos can leave an explicitly named output or
                // an already prepared copy inside their declared tree untouched.
                if (entry.getValue().equals(before.get(file)) && !inputs.contains(file.toString())) {
                    Output prior = outputs.get(root);
                    if (prior == null || !prior.previous.contains(relative)
                            || !insideDeclaredTree(file, root, inputs)) continue;
                }
                Output.copyChanged(file, output(root, project).staging.resolve(relative));
                namedOutputs.add(file.toString());
            }
            // A Mojo's outputDirectory parameter is not a request to monitor
            // every compiled class. Track the published resources below.
            inputs.remove(root.toString());
        }
        for (Output output : outputs.values()) {
            output.publish(Publisher.FINAL);
            if (output.compiled) project.setContextValue(BINARIES, output.directory.toString());
            inputs.add(output.directory.toString());
            for (Path file : output.published) {
                // Native tests rewrite the shared Maven output. The staged
                // binaries above, not those copies, are our compiler inputs.
                if (output.compilerFiles.contains(file)) continue;
                inputs.add(output.nativeDirectory.resolve(file).toString());
            }
        }
        project.setContextValue(MAIN, directories(project.getBuild().getOutputDirectory()));
        project.setContextValue(TEST, directories(project.getBuild().getTestOutputDirectory()));
        project.setContextValue(INPUTS, resourceSets);
    }

    private static boolean insideDeclaredTree(Path file, Path root, Set<String> inputs) {
        for (Path dir = file.getParent(); !dir.equals(root); dir = dir.getParent())
            if (inputs.contains(dir.toString())) return true;
        return false;
    }

    private void collectInputs(Xpp3Dom configuration, PluginParameterExpressionEvaluator evaluator,
            MojoExecution execution) throws Exception {
        if (Boolean.parseBoolean(String.valueOf(value(configuration.getChild("skip"), evaluator)))) return;
        Xpp3Dom configured = configuration.getChild("resources");
        if (configured == null) return;
        List<Resource> resources = new ArrayList<>();
        if (configured.getChildCount() == 0) {
            Object resolved = value(configured, evaluator);
            if (resolved instanceof Collection<?>)
                for (Object item : (Collection<?>) resolved) resources.add((Resource) item);
        } else {
            for (Xpp3Dom child : configured.getChildren()) {
                Resource resource = new Resource();
                resource.setDirectory(String.valueOf(value(child.getChild("directory"), evaluator)));
                resource.setIncludes(patterns(child.getChild("includes"), evaluator));
                resource.setExcludes(patterns(child.getChild("excludes"), evaluator));
                resources.add(resource);
            }
        }
        boolean defaults = !"false".equalsIgnoreCase(String.valueOf(value(configuration.getChild("addDefaultExcludes"), evaluator)));
        // Read the resource plugin's scanner defaults, not a different Plexus
        // version from the Probe's compile-time dependencies/Maven API realm.
        String[] defaultExcludes = defaults ? (String[]) execution.getMojoDescriptor().getPluginDescriptor()
            .getClassRealm().loadClass("org.codehaus.plexus.util.DirectoryScanner")
            .getField("DEFAULTEXCLUDES").get(null) : new String[0];
        for (Resource resource : resources) {
            Resource input = new Resource();
            input.setDirectory(evaluator.alignToBaseDirectory(new File(resource.getDirectory())).getCanonicalPath());
            input.setIncludes(new ArrayList<>(resource.getIncludes()));
            input.setExcludes(new ArrayList<>(resource.getExcludes()));
            for (String pattern : defaultExcludes) input.addExclude(pattern);
            resourceSets.add(input);
        }
    }

    private static Object value(Xpp3Dom node, PluginParameterExpressionEvaluator evaluator) throws Exception {
        return MojoParameters.value(node, evaluator);
    }

    private static List<String> patterns(Xpp3Dom node, PluginParameterExpressionEvaluator evaluator) throws Exception {
        List<String> result = new ArrayList<>();
        if (node != null) for (Xpp3Dom child : node.getChildren()) result.add(String.valueOf(value(child, evaluator)));
        return result;
    }

    private List<String> directories(String nativePath) throws Exception {
        Output output = outputs.get(new File(nativePath).getCanonicalFile().toPath());
        return output == null ? Collections.emptyList() : Collections.singletonList(output.directory.toString());
    }

    private static Set<Path> files(Path root) throws Exception {
        if (!Files.isDirectory(root)) return Collections.emptySet();
        try (Stream<Path> paths = Files.walk(root)) {
            return paths.filter(Files::isRegularFile).map(root::relativize).collect(Collectors.toCollection(LinkedHashSet::new));
        }
    }

    @Override
    public void close() throws Exception {
        List<Path> temporary = new ArrayList<>(compilerScratch);
        for (Output output : outputs.values()) temporary.add(output.staging);
        for (Path root : temporary) {
            try (Stream<Path> paths = Files.walk(root)) {
                for (Path path : paths.sorted(Comparator.reverseOrder()).collect(Collectors.toList())) Files.delete(path);
            }
        }
    }

    private enum Publisher { RESOURCES, COMPILER, FINAL }

    private static final class Output {
        final Path nativeDirectory, ownership, staging;
        Path directory;
        boolean compiled;
        Set<Path> published = Collections.emptySet();
        final Set<Path> compilerFiles = new HashSet<>();
        final Set<Path> previous;
        Output(Path destination, Path directory) throws Exception {
            this.nativeDirectory = destination;
            this.directory = directory;
            ownership = directory.resolveSibling(directory.getFileName() + ".files");
            previous = new LinkedHashSet<>();
            if (Files.isRegularFile(ownership))
                for (String name : Files.readAllLines(ownership, StandardCharsets.UTF_8)) previous.add(Paths.get(name));
            Files.createDirectories(directory);
            // Give Maven a fresh output set without deleting resources already
            // used by another cached launch/Test model.
            staging = Files.createTempDirectory(directory.getParent(), "resources-");
        }
        void publish(Publisher step) throws Exception {
            boolean removeObsolete = step == Publisher.FINAL;
            Set<Path> current = files(staging);
            if (step == Publisher.COMPILER) {
                compiled = true;
                // Keep metadata and bytecode together. Earlier resources in
                // the same tree are still owned by their own preparation step.
                for (Path file : current) if (!published.contains(file)) compilerFiles.add(file);
            }
            published = current;
            if (compiled && removeObsolete) {
                // A running JVM may load a class for the first time after Fast Test
                // refreshes this same module. Never change its classpath in place.
                MessageDigest hash = MessageDigest.getInstance("SHA-256");
                byte[] buffer = new byte[8192];
                for (Path file : new TreeSet<>(current)) {
                    Path path = staging.resolve(file);
                    hash.update((file + "\0" + Files.size(path) + "\0").getBytes(StandardCharsets.UTF_8));
                    try (InputStream in = Files.newInputStream(path)) {
                        for (int n; (n = in.read(buffer)) >= 0;) hash.update(buffer, 0, n);
                    }
                }
                directory = directory.resolveSibling(directory.getFileName() + "-classes")
                        .resolve(Base64.getUrlEncoder().withoutPadding().encodeToString(hash.digest()));
                Files.createDirectories(directory);
            }
            for (Path relative : current) {
                if (!compiled || removeObsolete) copyChanged(staging.resolve(relative), directory.resolve(relative));
                copyChanged(staging.resolve(relative), nativeDirectory.resolve(relative));
            }
            if (removeObsolete) {
                for (Path relative : files(directory)) if (!current.contains(relative)) Files.delete(directory.resolve(relative));
                for (Path relative : previous) if (!current.contains(relative)) Files.deleteIfExists(nativeDirectory.resolve(relative));
                Files.write(ownership, current.stream().map(Path::toString).collect(Collectors.toList()), StandardCharsets.UTF_8);
            }
        }
        private static void copyChanged(Path source, Path destination) throws Exception {
            if (sameContent(source, destination)) return;
            Files.createDirectories(destination.getParent());
            Files.copy(source, destination, StandardCopyOption.REPLACE_EXISTING);
        }
        private static boolean sameContent(Path source, Path destination) throws Exception {
            if (!Files.isRegularFile(destination) || Files.size(source) != Files.size(destination)) return false;
            try (InputStream left = Files.newInputStream(source);
                    DataInputStream right = new DataInputStream(Files.newInputStream(destination))) {
                byte[] a = new byte[8192], b = new byte[8192];
                for (int count; (count = left.read(a)) != -1;) {
                    right.readFully(b, 0, count);
                    for (int i = 0; i < count; i++) if (a[i] != b[i]) return false;
                }
                return right.read() == -1;
            } catch (EOFException shortened) {
                return false;
            }
        }
    }
}
